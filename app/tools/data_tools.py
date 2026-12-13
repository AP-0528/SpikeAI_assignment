"""Read tools for the client profile, Google Ads, change history and GA4."""
from __future__ import annotations

from .base import (ToolContext, ToolError, ToolOutput, aggregate, cap, check_group_by,
                   describe, enforce_paid_split, filter_rows, get_period, in_period, row_id,
                   totals)
from .changes import MAY_AFFECT, describe_event


def get_client_profile(ctx: ToolContext) -> ToolOutput:
    p = ctx.profile
    return ToolOutput(result=p, query="Built from meta.json and a scan of every dataset.",
                      sources={}, params={})


def _metrics_tool(ctx: ToolContext, dataset: str, period: str | None, start: str | None,
                  end: str | None, group_by: list[str] | None, filters: dict | None) -> ToolOutput:
    p = get_period(ctx, period, start, end, "period")
    notes: list[str] = []
    group_by = enforce_paid_split(dataset, check_group_by(dataset, group_by), filters, notes)
    rows = in_period(filter_rows(ctx, dataset, filters), p)
    if not rows:
        raise ToolError(f"No {dataset} rows match these filters in {p.start}..{p.end}.")
    result = {"period": p.to_dict(), "filters": filters or {}, "group_by": group_by,
              **totals(dataset, rows)}
    if group_by:
        result["groups"] = cap(aggregate(dataset, rows, group_by), notes)
    if notes:
        result["notes"] = notes
    return ToolOutput(result=result, query=describe(dataset, [p], filters, group_by),
                      sources={dataset: [row_id(r) for r in rows]},
                      params={"period": p.to_dict(), "group_by": group_by,
                              "filters": filters or {}})


def ads_campaign_metrics(ctx: ToolContext, period=None, start=None, end=None, group_by=None,
                         filters=None) -> ToolOutput:
    return _metrics_tool(ctx, "ads_campaign_daily", period, start, end, group_by, filters)


def ads_keyword_metrics(ctx: ToolContext, period=None, start=None, end=None, group_by=None,
                        filters=None) -> ToolOutput:
    return _metrics_tool(ctx, "ads_keyword_daily", period, start, end, group_by, filters)


def ga4_source_medium(ctx: ToolContext, period=None, start=None, end=None, group_by=None,
                      filters=None) -> ToolOutput:
    return _metrics_tool(ctx, "ga4_source_medium", period, start, end, group_by, filters)


def ga4_landing_page(ctx: ToolContext, period=None, start=None, end=None, group_by=None,
                     filters=None) -> ToolOutput:
    return _metrics_tool(ctx, "ga4_landing_page", period, start, end, group_by, filters)


def ads_change_history(ctx: ToolContext, period=None, start=None, end=None,
                       categories: list[str] | None = None,
                       campaign: str | None = None) -> ToolOutput:
    """Change events with local date, weekday, category and campaign."""
    p = get_period(ctx, period, start, end, "period", default=ctx.data_range)
    if categories:
        bad = [c for c in categories if c not in MAY_AFFECT]
        if bad:
            raise ToolError(f"Unknown categories {bad}. Use: {', '.join(MAY_AFFECT)}.")
    names = [c["campaign_name"] for c in ctx.profile["campaigns"]]
    if campaign and campaign not in names:
        raise ToolError(f"No campaign {campaign!r}. Campaigns: {names}.")
    events = []
    for ev in ctx.store.rows("ads_change_history"):
        d = describe_event(ev, ctx.tz, names)
        if not p.contains(d["local_date"]):
            continue
        if categories and d["category"] not in categories:
            continue
        if campaign and d["campaign"] not in (campaign, None):
            continue  # account level events affect every campaign
        events.append(d)
    events.sort(key=lambda d: d["timestamp_utc"])
    where = f"local date (account time zone {ctx.tz}) BETWEEN {p.start} AND {p.end}"
    if categories:
        where += f" AND category IN {categories}"
    if campaign:
        where += f" AND campaign IN ({campaign!r}, account-level)"
    return ToolOutput(
        result={"period": p.to_dict(), "timezone": ctx.tz, "count": len(events),
                "events": events,
                "note": "Timestamps are UTC in the source; local_date/weekday are in the "
                        "account time zone, matching the daily metrics."},
        query=f"FROM ads_change_history WHERE {where}. Category from resource_type/"
              f"change_type keywords; campaign linked by exact or inferred name match.",
        sources={"ads_change_history": [e["change_event_id"] for e in events]},
        params={"period": p.to_dict(), "categories": categories, "campaign": campaign})
