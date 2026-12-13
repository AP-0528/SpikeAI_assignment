"""Shared metric math, raw counts are summed first and ratios derived after."""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, timedelta
from typing import Callable, Iterable

from .channels import classify, is_paid

ADS_SUMS = ("impressions", "clicks", "cost", "conversions", "conversions_value")
GA4_SUMS = ("sessions", "engaged_sessions", "key_event_conversions", "purchase_revenue")


def div(a: float, b: float) -> float | None:
    return a / b if b else None


def rnd(x: float | None, nd: int = 2) -> float | None:
    if x is None:
        return None
    v = round(x, nd)
    return 0.0 if v == 0 else v  # avoid negative zero


def pct_change(new: float | None, old: float | None) -> float | None:
    if new is None or old is None or old == 0:
        return None
    return (new - old) / abs(old) * 100


# Google Ads metrics

def sum_ads(rows: Iterable[dict]) -> dict:
    s = defaultdict(float)
    for r in rows:
        for k in ADS_SUMS:
            s[k] += r.get(k) or 0
        is_ = r.get("search_impression_share")
        if is_:  # no impression share so eligible impressions are unknown
            eligible = (r.get("impressions") or 0) / is_
            s["_eligible"] += eligible
            s["_impr_is"] += r.get("impressions") or 0
            s["_lost_budget"] += eligible * (r.get("search_budget_lost_impression_share") or 0)
            s["_lost_rank"] += eligible * (r.get("search_rank_lost_impression_share") or 0)
    return dict(s)


DECIMALS = {"impressions": 0, "clicks": 0, "sessions": 0, "engaged_sessions": 0,
            "search_impression_share_pct": 1, "search_budget_lost_is_pct": 1,
            "search_rank_lost_is_pct": 1}


def display(raw: dict) -> dict:
    """Round raw metrics for display, counts as whole numbers."""
    out = {}
    for k, v in raw.items():
        nd = DECIMALS.get(k, 2)
        out[k] = None if v is None else (int(round(v)) if nd == 0 else rnd(v, nd))
    return out


def ads_metrics(s: dict, raw: bool = False) -> dict:
    """Metrics from raw sums, rounded for display unless raw is set."""
    cost, clicks, conv = s.get("cost", 0), s.get("clicks", 0), s.get("conversions", 0)
    impr, value = s.get("impressions", 0), s.get("conversions_value", 0)
    elig = s.get("_eligible", 0)
    out = {
        "impressions": impr,
        "clicks": clicks,
        "cost": cost,
        "conversions": conv,
        "conversions_value": value,
        "cost_per_conversion": div(cost, conv),
        "cpc": div(cost, clicks),
        "ctr_pct": _pct(div(clicks, impr)),
        "conversion_rate_pct": _pct(div(conv, clicks)),
        "roas": div(value, cost),
    }
    if elig:
        out["search_impression_share_pct"] = _pct(div(s["_impr_is"], elig))
        out["search_budget_lost_is_pct"] = _pct(div(s["_lost_budget"], elig))
        out["search_rank_lost_is_pct"] = _pct(div(s["_lost_rank"], elig))
    return out if raw else display(out)


# GA4 metrics

def sum_ga4(rows: Iterable[dict]) -> dict:
    s = defaultdict(float)
    for r in rows:
        for k in GA4_SUMS:
            s[k] += r.get(k) or 0
    return dict(s)


def ga4_metrics(s: dict, raw: bool = False) -> dict:
    sessions = s.get("sessions", 0)
    out = {
        "sessions": sessions,
        "engaged_sessions": s.get("engaged_sessions", 0),
        "key_events": s.get("key_event_conversions", 0),
        "revenue": s.get("purchase_revenue", 0),
        "key_event_rate_pct": _pct(div(s.get("key_event_conversions", 0), sessions)),
        "engagement_rate_pct": _pct(div(s.get("engaged_sessions", 0), sessions)),
    }
    return out if raw else display(out)


def _pct(x: float | None) -> float | None:
    return None if x is None else x * 100


# Grouping

def week_start(d: str) -> str:
    dt = date.fromisoformat(d)
    return (dt - timedelta(days=dt.weekday())).isoformat()


def group_key_fn(key: str) -> Callable[[dict], object]:
    """Value of one group key for a row, including week, channel and source medium."""
    if key == "week":
        return lambda r: week_start(r["date"])
    if key == "channel":
        return lambda r: classify(r["session_source"], r["session_medium"])
    if key == "paid":
        return lambda r: "paid" if is_paid(classify(r["session_source"], r["session_medium"])) \
            else "non_paid"
    if key == "source_medium":
        return lambda r: f'{r["session_source"]} / {r["session_medium"]}'
    if key == "campaign":
        return lambda r: r["campaign_name"]
    return lambda r: r[key]


def group_rows(rows: list[dict], group_by: list[str]) -> dict[tuple, list[dict]]:
    fns = [group_key_fn(k) for k in group_by]
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        groups[tuple(f(r) for f in fns)].append(r)
    return dict(sorted(groups.items(), key=lambda kv: tuple(str(x) for x in kv[0])))


# Exact rounding

def round_preserving_sum(values: list[float], nd: int = 2,
                         target: float | None = None) -> tuple[list[float], float]:
    """Round values so the rounded parts add up exactly to the rounded total."""
    scale = 10 ** nd
    exact = [v * scale for v in values]
    total = round(target * scale) if target is not None else round(sum(exact))
    parts = [math.floor(x) for x in exact]
    leftover = total - sum(parts)
    by_fraction = sorted(range(len(values)), key=lambda i: exact[i] - parts[i], reverse=True)
    if leftover >= 0:  # give missing units to the largest remainders
        for k in range(leftover):
            parts[by_fraction[k % len(parts)]] += 1
    else:  # take extra units from the smallest remainders
        for k in range(-leftover):
            parts[by_fraction[-1 - (k % len(parts))]] -= 1
    return [rnd(p / scale, nd) for p in parts], rnd(total / scale, nd)
