"""Chat sessions stored in SQLite, each bound to one client when created."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .evidence import EvidenceStore

_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


class SessionError(Exception):
    pass


class SessionClientMismatch(SessionError):
    """Session exists but belongs to another client."""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Turn:
    id: int
    user: str
    started_at: str = field(default_factory=now)
    status: str = "running"  # running, done, interrupted or error
    messages: list[dict] = field(default_factory=list)  # assistant and tool messages of this turn
    answer: str | None = None  # final answer text
    shown: str | None = None  # what the user saw, answer plus sources
    evidence_ids: list[str] = field(default_factory=list)
    verification: dict | None = None
    cost_usd: float = 0.0
    llm_calls: int = 0
    error: str | None = None
    model: str | None = None  # model that answered


@dataclass
class Session:
    session_id: str
    client_id: str
    account: dict  # client name, Ads id and GA4 property
    created_at: str = field(default_factory=now)
    turns: list[Turn] = field(default_factory=list)
    evidence: EvidenceStore = field(default_factory=EvidenceStore)
    cost_usd: float = 0.0

    def to_json(self) -> str:
        return json.dumps({
            "session_id": self.session_id, "client_id": self.client_id,
            "account": self.account, "created_at": self.created_at,
            "turns": [t.__dict__ for t in self.turns],
            "evidence": self.evidence.to_list(), "cost_usd": self.cost_usd})

    @classmethod
    def from_json(cls, text: str) -> "Session":
        d = json.loads(text)
        return cls(session_id=d["session_id"], client_id=d["client_id"], account=d["account"],
                   created_at=d["created_at"], turns=[Turn(**t) for t in d["turns"]],
                   evidence=EvidenceStore.from_list(d["evidence"]), cost_usd=d["cost_usd"])


class SessionStore:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path or os.getenv("SESSIONS_DB", "./data/sessions.db"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._conn() as c:
            c.execute("CREATE TABLE IF NOT EXISTS sessions (session_id TEXT PRIMARY KEY, "
                      "client_id TEXT NOT NULL, data TEXT NOT NULL, updated_at TEXT NOT NULL)")
            # Hidden sessions stay saved but are left out of the page list.
            cols = {r[1] for r in c.execute("PRAGMA table_info(sessions)")}
            if "hidden" not in cols:
                c.execute("ALTER TABLE sessions ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0")

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    def get(self, session_id: str) -> Session | None:
        with self._lock, self._conn() as c:
            row = c.execute("SELECT data FROM sessions WHERE session_id = ?",
                            (session_id,)).fetchone()
        return Session.from_json(row[0]) if row else None

    def open(self, session_id: str, client_id: str, account: dict) -> tuple[Session, bool]:
        """Load the session or create it for this client."""
        if not isinstance(session_id, str) or not _SESSION_ID_RE.match(session_id):
            raise SessionError("session_id must be 1-128 characters: letters, digits, . _ : -")
        existing = self.get(session_id)
        if existing:
            if existing.client_id != client_id:
                raise SessionClientMismatch(
                    "This session belongs to a different client. Start a new session_id "
                    "for this client.")
            return existing, False
        s = Session(session_id=session_id, client_id=client_id, account=account)
        self.save(s)
        return s, True

    def list_for_client(self, client_id: str, limit: int = 50) -> list[dict]:
        """Short summaries of a client's visible sessions, newest first."""
        with self._lock, self._conn() as c:
            rows = c.execute("SELECT data, updated_at FROM sessions WHERE client_id = ? "
                             "AND hidden = 0 ORDER BY updated_at DESC LIMIT ?",
                             (client_id, limit)).fetchall()
        out = []
        for data, updated_at in rows:
            d = json.loads(data)
            turns = d.get("turns") or []
            out.append({"session_id": d["session_id"], "updated_at": updated_at,
                        "turns": len(turns), "cost_usd": round(d.get("cost_usd") or 0, 4),
                        "first_question": turns[0]["user"] if turns else ""})
        return out

    def set_hidden(self, session_ids: list[str] | None = None, hidden: bool = True) -> int:
        """Hide or show sessions in the page list, nothing is deleted."""
        with self._lock, self._conn() as c:
            if session_ids is None:
                cur = c.execute("UPDATE sessions SET hidden = ?", (int(hidden),))
            else:
                cur = c.executemany("UPDATE sessions SET hidden = ? WHERE session_id = ?",
                                    [(int(hidden), i) for i in session_ids])
            return cur.rowcount

    def save(self, s: Session) -> None:
        with self._lock, self._conn() as c:
            c.execute("INSERT INTO sessions (session_id, client_id, data, updated_at) "
                      "VALUES (?, ?, ?, ?) ON CONFLICT(session_id) DO UPDATE SET "
                      "data = excluded.data, updated_at = excluded.updated_at",
                      (s.session_id, s.client_id, s.to_json(), now()))
