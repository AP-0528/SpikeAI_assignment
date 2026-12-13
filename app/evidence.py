"""Evidence store, every tool result is saved as a numbered record with its source rows."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone


@dataclass
class Evidence:
    id: str
    tool: str
    params: dict
    query: str
    sources: dict[str, list[str]]  # row ids used per dataset
    result: dict
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def source_summary(self) -> dict:
        """Short view for the model with row counts and first and last ids."""
        out = {}
        for ds, ids in self.sources.items():
            out[ds] = {"rows": len(ids)}
            if len(ids) <= 5:
                out[ds]["ids"] = ids
            else:
                out[ds]["first"], out[ds]["last"] = ids[0], ids[-1]
        return out

    def numbers(self) -> list[float]:
        """Every number in the result, used by the verifier."""
        found: list[float] = []

        def walk(x):
            if isinstance(x, bool):
                return
            if isinstance(x, (int, float)):
                found.append(float(x))
            elif isinstance(x, dict):
                for v in x.values():
                    walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)

        walk(self.result)
        return found


class EvidenceStore:
    def __init__(self, records: list[Evidence] | None = None):
        self._records: dict[str, Evidence] = {r.id: r for r in (records or [])}

    def add(self, tool: str, params: dict, query: str, sources: dict[str, list[str]],
            result: dict, prefix: str = "E") -> Evidence:
        """E records are client data and W records are web results."""
        n = sum(1 for i in self._records if i.startswith(prefix)) + 1
        ev = Evidence(id=f"{prefix}{n}", tool=tool, params=params, query=query,
                      sources={k: sorted(set(v)) for k, v in sources.items()}, result=result)
        self._records[ev.id] = ev
        return ev

    def get(self, evidence_id: str) -> Evidence:
        try:
            return self._records[evidence_id]
        except KeyError:
            raise KeyError(f"No evidence {evidence_id!r} in this session.") from None

    def all(self) -> list[Evidence]:
        return list(self._records.values())

    def to_list(self) -> list[dict]:
        return [asdict(r) for r in self._records.values()]

    @classmethod
    def from_list(cls, items: list[dict]) -> "EvidenceStore":
        return cls([Evidence(**i) for i in items])
