"""Single place where client data is read, every read is checked against the session client."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

# The only files a tool may read, callers pass a name and never a path.
DATASETS = (
    "ads_campaign_daily",
    "ads_keyword_daily",
    "ads_change_history",
    "ga4_source_medium",
    "ga4_landing_page",
)

# Client ids are plain folder names, which blocks paths and dots.
_CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


class PermissionDenied(Exception):
    """Raised when a request reaches outside the session client."""


class ClientNotFound(Exception):
    """Raised when there is no data folder for the client."""


class DatasetNotFound(Exception):
    """Raised for an unknown dataset or a missing file."""


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


@dataclass(frozen=True)
class ClientContext:
    """The one client a session may see, fixed once created."""

    client_id: str
    root: Path  # resolved folder of this client

    @classmethod
    def open(cls, client_id: str, fixtures_dir: Path) -> "ClientContext":
        if not isinstance(client_id, str) or not _CLIENT_ID_RE.match(client_id):
            raise ClientNotFound(f"Invalid client_id: {client_id!r}")
        base = Path(fixtures_dir).resolve()
        # Folder name must match exactly, case included.
        if client_id not in list_client_ids(base):
            raise ClientNotFound(f"No data for client_id {client_id!r}")
        root = (base / client_id).resolve()
        # Symlinks are resolved so a link to another client folder is refused.
        if root != base / client_id or not _is_within(root, base):
            raise ClientNotFound(f"Invalid client_id: {client_id!r}")
        return cls(client_id=client_id, root=root)

    def check(self, requested_client_id: str | None) -> None:
        """Refuse any client other than the session client without saying if it exists."""
        if requested_client_id is None or requested_client_id == self.client_id:
            return
        raise PermissionDenied(
            f"Access denied: this session is scoped to client '{self.client_id}'. "
            f"Data for any other client cannot be read from this session."
        )


@dataclass
class DataStore:
    """Reads one client's files and cannot be pointed anywhere else."""

    ctx: ClientContext
    _cache: dict = field(default_factory=dict, repr=False)
    warnings: list[str] = field(default_factory=list)

    def _path(self, name: str) -> Path:
        if name != "meta" and name not in DATASETS:
            raise DatasetNotFound(f"Unknown dataset {name!r}. Known: {', '.join(DATASETS)}")
        path = (self.ctx.root / f"{name}.json").resolve()
        if not _is_within(path, self.ctx.root):
            raise PermissionDenied("Access denied: path is outside this client's data.")
        if not path.is_file():
            raise DatasetNotFound(f"Dataset {name!r} is missing for this client.")
        return path

    def _load(self, name: str):
        path = self._path(name)
        mtime = path.stat().st_mtime_ns
        hit = self._cache.get(name)
        if hit and hit[0] == mtime:
            return hit[1]
        with path.open() as f:
            data = json.load(f)
        # File says which client it belongs to, a mismatch becomes a data warning.
        file_client = data.get("client_id") if isinstance(data, dict) else None
        if file_client is not None and file_client != self.ctx.client_id:
            msg = (f"{name}.json declares client_id '{file_client}' but lives in folder "
                   f"'{self.ctx.client_id}'.")
            if msg not in self.warnings:
                self.warnings.append(msg)
        self._cache[name] = (mtime, data)
        return data

    def meta(self) -> dict:
        return dict(self._load("meta"))

    def rows(self, dataset: str, client_id: str | None = None) -> list[dict]:
        """All rows of one dataset for the session client."""
        self.ctx.check(client_id)
        if dataset not in DATASETS:
            raise DatasetNotFound(f"Unknown dataset {dataset!r}. Known: {', '.join(DATASETS)}")
        data = self._load(dataset)
        rows = data["rows"] if isinstance(data, dict) else data
        return [dict(r) for r in rows]  # copies so callers cannot change the cache

    def file_header(self, dataset: str) -> dict:
        """Extra fields of a dataset file such as currency and timezone."""
        data = self._load(dataset)
        return {k: v for k, v in data.items() if k != "rows"} if isinstance(data, dict) else {}


def list_client_ids(fixtures_dir: Path) -> list[str]:
    """Client folders on disk, only used to validate a new session."""
    base = Path(fixtures_dir)
    if not base.is_dir():
        return []
    return sorted(p.name for p in base.iterdir()
                  if p.is_dir() and _CLIENT_ID_RE.match(p.name) and (p / "meta.json").is_file())
