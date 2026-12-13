"""Change history helpers that categorise each event and link it to a campaign."""
from __future__ import annotations

import re

from ..dates import WEEKDAYS, utc_to_local

# What each kind of change could move, shown as a hint and never as a conclusion.
MAY_AFFECT = {
    "tracking": "Ads-reported conversions only (a measurement change, not real performance). "
                "GA4 key events are not affected, so compare Ads with GA4.",
    "budget": "spend, impressions, budget-lost impression share",
    "bidding": "CPC, impression share, conversion rate, cost per conversion",
    "keywords": "traffic volume and mix, CTR, conversion rate",
    "landing_page": "conversion rate after the click (check GA4 landing pages)",
    "ads": "CTR and conversion rate",
    "status": "traffic volume (something paused or enabled)",
    "targeting": "traffic volume and mix",
    "other": "unknown; check the metrics around the change date",
}


def categorize(ev: dict) -> str:
    rt = (ev.get("resource_type") or "").upper()
    ct = (ev.get("change_type") or "").upper()
    if rt == "CONVERSION_ACTION" or any(k in ct for k in
                                        ("COUNTING", "ATTRIBUTION", "CONVERSION", "TRACKING")):
        return "tracking"
    if "BUDGET" in ct or "BUDGET" in rt:
        return "budget"
    if "BID" in ct:
        return "bidding"
    if "KEYWORD" in rt or "KEYWORD" in ct:
        return "keywords"
    if "URL" in ct:
        return "landing_page"
    if (rt.startswith("AD") and rt != "AD_GROUP") or "AD_COPY" in ct or "HEADLINE" in ct:
        return "ads"
    if any(k in ct for k in ("STATUS", "PAUSED", "ENABLED", "REMOVED")):
        return "status"
    if any(k in ct or k in rt for k in ("TARGET", "AUDIENCE", "LOCATION", "SCHEDULE")):
        return "targeting"
    return "other"


_GENERIC_WORDS = {"search", "display", "shopping", "video", "pmax", "performance", "max",
                  "all", "products", "campaign", "remarketing", "the", "and"}


def _tokens(s: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", s.lower()) if len(t) > 2}


def map_to_campaign(ev: dict, campaign_names: list[str]) -> tuple[str | None, str]:
    """Find the campaign an event belongs to and how it was matched."""
    name = ev.get("resource_name") or ""
    if name in campaign_names:
        return name, "exact"
    if categorize(ev) == "tracking":
        return None, "account"
    words = _tokens(name)
    hits = [c for c in campaign_names if (_tokens(c) - _GENERIC_WORDS) & words]
    if len(hits) == 1:
        return hits[0], "inferred"
    return None, "unmapped"


def describe_event(ev: dict, tz: str, campaign_names: list[str]) -> dict:
    local = utc_to_local(ev["timestamp_utc"], tz)
    campaign, how = map_to_campaign(ev, campaign_names)
    cat = categorize(ev)
    return {
        "change_event_id": ev["change_event_id"],
        "timestamp_utc": ev["timestamp_utc"],
        "local_date": local.date().isoformat(),
        "local_time": local.strftime("%H:%M"),
        "weekday": WEEKDAYS[local.weekday()],
        "resource_type": ev.get("resource_type"),
        "resource_name": ev.get("resource_name"),
        "change_type": ev.get("change_type"),
        "old_value": ev.get("old_value"),
        "new_value": ev.get("new_value"),
        "user": ev.get("user_email"),
        "category": cat,
        "campaign": campaign,
        "campaign_match": how,
        "may_affect": MAY_AFFECT[cat],
    }
