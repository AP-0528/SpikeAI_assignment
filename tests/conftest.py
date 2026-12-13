"""Shared test helpers, including a modified copy of the sample data to test on unseen data."""
from __future__ import annotations

import json
import shutil
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SAMPLE_FIXTURES = ROOT / "fixtures"
SCALE_FIELDS = {"cost", "conversions", "conversions_value", "impressions", "clicks",
                "sessions", "total_users", "engaged_sessions", "key_event_conversions",
                "purchase_revenue"}


def _shift(value: str, days: int) -> str:
    if "T" in value:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00")) + timedelta(days=days)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return (date.fromisoformat(value) + timedelta(days=days)).isoformat()


def _transform(obj, shift_days: int, scale: float):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in {"date", "data_start", "data_end", "timestamp_utc"} and isinstance(v, str):
                out[k] = _shift(v, shift_days)
            elif k in SCALE_FIELDS and isinstance(v, (int, float)) and scale != 1:
                out[k] = round(v * scale, 2) if isinstance(v, float) else int(round(v * scale))
            else:
                out[k] = _transform(v, shift_days, scale)
        return out
    if isinstance(obj, list):
        return [_transform(v, shift_days, scale) for v in obj]
    return obj


def make_fixtures(dest: Path, rename: dict[str, str] | None = None, shift_days: int = 0,
                  scale: float = 1.0) -> Path:
    """Copy the sample fixtures with renamed clients, shifted dates and scaled values."""
    rename = rename or {}
    dest.mkdir(parents=True, exist_ok=True)
    for client_dir in sorted(p for p in SAMPLE_FIXTURES.iterdir() if p.is_dir()):
        old = client_dir.name
        new = rename.get(old, old)
        out_dir = dest / new
        out_dir.mkdir()
        for f in client_dir.glob("*.json"):
            data = _transform(json.loads(f.read_text()), shift_days, scale)
            text = json.dumps(data)
            if new != old:
                text = text.replace(f'"{old}-', f'"{new}-').replace(f'"client_id": "{old}"',
                                                                    f'"client_id": "{new}"')
            (out_dir / f.name).write_text(text)
    return dest


@pytest.fixture
def sample_dir() -> Path:
    return SAMPLE_FIXTURES


@pytest.fixture
def tmp_fixtures(tmp_path):
    """Factory that builds a modified fixtures folder."""
    counter = {"n": 0}

    def _make(**kw):
        counter["n"] += 1
        return make_fixtures(tmp_path / f"fx{counter['n']}", **kw)

    return _make


@pytest.fixture
def copy_client(tmp_path):
    """Copy one sample client into a fresh folder to edit in a test."""
    def _copy(client: str = "acme") -> Path:
        base = tmp_path / "edit"
        shutil.copytree(SAMPLE_FIXTURES / client, base / client)
        return base

    return _copy


@pytest.fixture(autouse=True)
def placeholder_llm_settings(monkeypatch):
    """Tests never call a real model, so they use fake settings and never need the env file."""
    monkeypatch.setenv("LLM_API_KEY", "test-key-not-real")
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:9")
