"""Shared helpers for tools, session context, periods, filters and totals."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..data_access import DataStore
from ..dates import Period, parse_date, previous_period, resolve_named_period, validate_range
from ..evidence import EvidenceStore
from ..metrics import (ads_metrics, ga4_metrics, group_key_fn, group_rows, sum_ads, sum_ga4)
from ..profile import build_profile

MAX_GROUPS = 150  # max rows returned to the model, it is told when results are cut


class ToolError(ValueError):
    """Request the tool cannot answer as asked."""


@dataclass
class ToolOutput:
    result: dict
    query: str  # plain description of the filter and calculation
    sources: dict[str, list[str]]  # row ids used per dataset
    params: dict  # resolved parameters with real dates
    record: bool = True  # false when the result is not data, like a saved report
    prefix: str = "E"  # W for web results


@dataclass
class ToolContext:
    store: DataStore
    evidence: EvidenceStore = field(default_factory=EvidenceStore)
    session_id: str = "adhoc"
    llm: object | None = None  # LLM client for tools that need one
    _profile: dict | None = None

    @property
    def profile(self) -> dict:
        if self._profile is None:
            self._profile = build_profile(self.store)
        return self._profile

    @property
    def data_range(self) -> Period:
        p = self.profile["periods"]["all_data"]
        return Period(parse_date(p["start"]), parse_date(p["end"]), "all_data")

    @property
    def tz(self) -> str:
        return self.profile["timezone"]


# Periods

def get_period(ctx: ToolContext, name: str | None, start: str | None, end: str | None,
               label: str = "", default: Period | None = None) -> Period:
    """Named or explicit period, checked against the data."""
    if start or end:
        if not (start and end):
            raise ToolError(f"Give both start and end for the {label or 'period'}.")
        return validate_range(start, end, ctx.data_range, label)
    if name:
        p = resolve_named_period(name, ctx.data_range)
        return Period(p.start, p.end, label or p.label)
    if default is not None:
        return default
    raise ToolError(f"Missing {label or 'period'}: give a named period or start and end.")


PERIOD_PAIR_ARGS = ("current_period", "current_start", "current_end",
                    "previous_period", "previous_start", "previous_end")


def get_period_pair(ctx: ToolContext, args: dict, notes: list[str]) -> tuple[Period, Period]:
    """Current and previous periods, previous defaults to the one right before."""
    cur = get_period(ctx, args.get("current_period"), args.get("current_start"),
                     args.get("current_end"), "current")
    if any(args.get(k) for k in ("previous_period", "previous_start", "previous_end")):
        prev = get_period(ctx, args.get("previous_period"), args.get("previous_start"),
                          args.get("previous_end"), "previous")
    else:
        d = previous_period(cur)
        prev = validate_range(d.start, d.end, ctx.data_range, "previous")
    if prev.start <= cur.end and cur.start <= prev.end:
        raise ToolError(f"current ({cur.start}..{cur.end}) and previous "
                        f"({prev.start}..{prev.end}) overlap.")
    if prev.days != cur.days:
        notes.append(f"current has {cur.days} days but previous has {prev.days}: compare "
                     f"rates (CPA, CPC, CVR), not totals (cost, conversions).")
    return cur, prev


# Datasets

# how to read each filter or group key from a row
DATASET_KEYS = {
    "ads_campaign_daily": ("campaign", "campaign_id", "campaign_type", "device"),
    "ads_keyword_daily": ("campaign", "ad_group", "keyword", "match_type", "device"),
    "ga4_source_medium": ("channel", "paid", "source_medium", "session_source",
                          "session_medium"),
    "ga4_landing_page": ("channel", "paid", "source_medium", "session_source",
                         "session_medium", "landing_page"),
}
TIME_KEYS = ("date", "week")


def kind(dataset: str) -> str:
    return "ads" if dataset.startswith("ads_") else "ga4"


def _norm(v) -> str:
    return str(v).strip().lower()


def filter_rows(ctx: ToolContext, dataset: str, filters: dict | None) -> list[dict]:
    """Rows matching the filters, unknown keys or values are errors and never an empty result."""
    if dataset not in DATASET_KEYS:
        raise ToolError(f"Unknown dataset {dataset!r}. Use one of {', '.join(DATASET_KEYS)}.")
    rows = ctx.store.rows(dataset)
    for key, wanted in (filters or {}).items():
        if wanted in (None, [], ""):
            continue
        if key not in DATASET_KEYS[dataset]:
            raise ToolError(f"Cannot filter {dataset} by {key!r}. "
                            f"Filter keys: {', '.join(DATASET_KEYS[dataset])}.")
        wanted = wanted if isinstance(wanted, list) else [wanted]
        fn = group_key_fn(key)
        available = {_norm(fn(r)): fn(r) for r in rows}
        missing = [w for w in wanted if _norm(w) not in available]
        if missing:
            raise ToolError(f"No {key} named {missing} in {dataset}. Available: "
                            f"{sorted(str(v) for v in available.values())}.")
        keep = {_norm(w) for w in wanted}
        rows = [r for r in rows if _norm(fn(r)) in keep]
    return rows


def in_period(rows: list[dict], p: Period) -> list[dict]:
    s, e = p.start.isoformat(), p.end.isoformat()
    return [r for r in rows if s <= r["date"] <= e]


def check_group_by(dataset: str, group_by: list[str] | None) -> list[str]:
    group_by = list(group_by or [])
    allowed = DATASET_KEYS[dataset] + TIME_KEYS
    bad = [g for g in group_by if g not in allowed]
    if bad:
        raise ToolError(f"Cannot group {dataset} by {bad}. Allowed: {', '.join(allowed)}.")
    return group_by


def enforce_paid_split(dataset: str, group_by: list[str], filters: dict | None,
                       notes: list[str]) -> list[str]:
    """Never mix paid and non paid GA4 traffic in one figure."""
    if kind(dataset) != "ga4":
        return group_by
    splits = {"channel", "paid", "source_medium", "session_source", "session_medium"}
    if splits & set(group_by) or splits & set((filters or {}).keys()):
        return group_by
    notes.append("GA4 results were split by channel automatically so paid and non-paid "
                 "traffic are never added together.")
    return ["channel"] + group_by


def metrics_for(dataset: str, rows: list[dict], raw: bool = False) -> dict:
    if kind(dataset) == "ads":
        return ads_metrics(sum_ads(rows), raw=raw)
    return ga4_metrics(sum_ga4(rows), raw=raw)


def row_id(r: dict) -> str:
    return r.get("row_id") or r.get("change_event_id")


def aggregate(dataset: str, rows: list[dict], group_by: list[str]) -> list[dict]:
    """One row per group with its metrics."""
    out = []
    for key, grp in group_rows(rows, group_by).items():
        out.append({**dict(zip(group_by, key)), **metrics_for(dataset, grp)})
    return out


def totals(dataset: str, rows: list[dict]) -> dict:
    """Ads gets one total, GA4 gets separate paid and non paid totals."""
    if kind(dataset) == "ads":
        return {"total": metrics_for(dataset, rows)}
    by_paid = group_rows(rows, ["paid"])
    return {"totals_by_paid": {k[0]: metrics_for(dataset, g) for k, g in by_paid.items()}}


FORMULAS = {
    "ads": ("cost_per_conversion = SUM(cost)/SUM(conversions); cpc = SUM(cost)/SUM(clicks); "
            "conversion_rate_pct = 100*SUM(conversions)/SUM(clicks); ctr_pct = "
            "100*SUM(clicks)/SUM(impressions); roas = SUM(conversions_value)/SUM(cost); "
            "impression-share metrics weighted by eligible impressions (impressions / "
            "search_impression_share)"),
    "ga4": ("key_events = SUM(key_event_conversions); revenue = SUM(purchase_revenue); "
            "key_event_rate_pct = 100*SUM(key_event_conversions)/SUM(sessions); "
            "channel from session source/medium (google / cpc = google_ads)"),
}


def describe(dataset: str, periods: list[Period], filters: dict | None,
             group_by: list[str]) -> str:
    """Plain description of what was computed, shown to the user."""
    where = " OR ".join(f"date BETWEEN {p.start} AND {p.end}" for p in periods)
    if len(periods) > 1:
        where = f"({where})"
    for k, v in (filters or {}).items():
        if v not in (None, [], ""):
            vals = v if isinstance(v, list) else [v]
            where += f" AND {k} IN ({', '.join(repr(x) for x in vals)})"
    gb = f" GROUP BY {', '.join(group_by)}" if group_by else ""
    return f"FROM {dataset} WHERE {where}{gb}. {FORMULAS[kind(dataset)]}."


def cap(groups: list[dict], notes: list[str]) -> list[dict]:
    if len(groups) > MAX_GROUPS:
        notes.append(f"Showing {MAX_GROUPS} of {len(groups)} groups; narrow the filters "
                     f"or group_by to see the rest.")
        return groups[:MAX_GROUPS]
    return groups
