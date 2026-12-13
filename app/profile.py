"""Client profile built from the data so the model knows what exists without guessing."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta

from .channels import classify
from .data_access import DATASETS, DataStore, DatasetNotFound
from .dates import (NAMED_PERIODS, Period, last_complete_week, parse_date, previous_period,
                    utc_to_local, week_calendar)


def _data_range(store: DataStore, meta: dict, notes: list[str]) -> Period:
    """Date range where both the meta file and the actual rows have data."""
    actual_start = actual_end = None
    for ds in ("ads_campaign_daily", "ga4_source_medium"):
        try:
            dates = [r["date"] for r in store.rows(ds)]
        except DatasetNotFound:
            notes.append(f"Dataset {ds} is missing.")
            continue
        if not dates:
            notes.append(f"Dataset {ds} has no rows.")
            continue
        s, e = parse_date(min(dates)), parse_date(max(dates))
        if (min(dates), max(dates)) != (meta.get("data_start"), meta.get("data_end")):
            notes.append(f"{ds} covers {s}..{e}, but meta.json says "
                         f"{meta.get('data_start')}..{meta.get('data_end')}.")
        actual_start = s if actual_start is None else max(actual_start, s)
        actual_end = e if actual_end is None else min(actual_end, e)

    start, end = actual_start, actual_end
    if meta.get("data_start"):
        ms = parse_date(meta["data_start"])
        start = ms if start is None else max(start, ms)
    if meta.get("data_end"):
        me = parse_date(meta["data_end"])
        end = me if end is None else min(end, me)
    if start is None or end is None:
        raise DatasetNotFound("Cannot determine the data's date range.")
    return Period(start, end, "all_data")


def _missing_days(dates: set[str], p: Period) -> list[str]:
    return [(p.start + timedelta(days=i)).isoformat() for i in range(p.days)
            if (p.start + timedelta(days=i)).isoformat() not in dates]


def build_profile(store: DataStore) -> dict:
    notes: list[str] = []
    meta = store.meta()
    tz = meta.get("timezone") or "UTC"
    if not meta.get("timezone"):
        notes.append("meta.json has no timezone; change timestamps are compared as UTC dates.")

    data = _data_range(store, meta, notes)

    periods: dict = {"all_data": data.to_dict()}
    try:
        lw = last_complete_week(data)
        wbl = previous_period(lw, "week_before_last")
        periods["last_week"] = {**lw.to_dict(), "calendar": week_calendar(lw)}
        if wbl.start >= data.start:
            periods["week_before_last"] = {**wbl.to_dict(), "calendar": week_calendar(wbl)}
        else:
            notes.append("The data has no full week before last_week.")
        if data.end != lw.end:
            notes.append(f"The data runs past the last complete week (to {data.end}); "
                         f"days after {lw.end} form a partial week.")
    except ValueError as e:
        notes.append(str(e))

    # Campaigns and devices
    camp_rows = store.rows("ads_campaign_daily")
    campaigns: dict = {}
    camp_dates = set()
    for r in camp_rows:
        camp_dates.add(r["date"])
        c = campaigns.setdefault(r["campaign_id"], {
            "campaign_id": r["campaign_id"], "campaign_name": r["campaign_name"],
            "campaign_type": r["campaign_type"], "first_date": r["date"],
            "last_date": r["date"], "devices": set()})
        c["first_date"] = min(c["first_date"], r["date"])
        c["last_date"] = max(c["last_date"], r["date"])
        c["devices"].add(r["device"])
    for c in campaigns.values():
        c["devices"] = sorted(c["devices"])
    gaps = _missing_days(camp_dates, data)
    if gaps:
        notes.append(f"ads_campaign_daily has no rows on {len(gaps)} day(s): "
                     f"{', '.join(gaps[:10])}{' ...' if len(gaps) > 10 else ''}.")

    # Keywords per campaign
    kw_by_campaign = defaultdict(set)
    try:
        for r in store.rows("ads_keyword_daily"):
            kw_by_campaign[r["campaign_name"]].add((r["keyword"], r["match_type"]))
    except DatasetNotFound:
        notes.append("Keyword data is missing.")

    # Change history
    changes: dict = {"count": 0}
    try:
        ch = store.rows("ads_change_history")
        local_dates = [utc_to_local(r["timestamp_utc"], tz).date().isoformat() for r in ch]
        changes = {
            "count": len(ch),
            "first_local_date": min(local_dates) if local_dates else None,
            "last_local_date": max(local_dates) if local_dates else None,
            "by_change_type": dict(Counter(r["change_type"] for r in ch)),
            "by_resource_type": dict(Counter(r["resource_type"] for r in ch)),
        }
    except DatasetNotFound:
        notes.append("Change history is missing.")

    # GA4 channels
    ga4_sources = sorted({(r["session_source"], r["session_medium"])
                          for r in store.rows("ga4_source_medium")})
    landing_pages: list[str] = []
    try:
        landing_pages = sorted({r["landing_page"] for r in store.rows("ga4_landing_page")})
    except DatasetNotFound:
        notes.append("GA4 landing-page data is missing.")

    notes.extend(store.warnings)

    return {
        "client_id": store.ctx.client_id,
        "client_name": meta.get("client_name"),
        "currency": meta.get("currency"),
        "timezone": tz,
        "google_ads_customer_id": meta.get("google_ads_customer_id"),
        "ga4_property": meta.get("ga4_property"),
        "periods": periods,
        "named_periods_available": NAMED_PERIODS,
        "campaigns": sorted(campaigns.values(), key=lambda c: (c["campaign_type"], c["campaign_name"])),
        "campaign_types": sorted({c["campaign_type"] for c in campaigns.values()}),
        "devices": sorted({d for c in campaigns.values() for d in c["devices"]}),
        "keywords_per_campaign": {k: len(v) for k, v in sorted(kw_by_campaign.items())},
        "change_history": changes,
        "ga4_source_mediums": [{"source": s, "medium": m, "channel": classify(s, m)}
                               for s, m in ga4_sources],
        "ga4_landing_pages": landing_pages,
        "datasets": list(DATASETS),
        "data_quality_notes": notes,
    }
