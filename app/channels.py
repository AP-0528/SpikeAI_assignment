"""Sort GA4 source and medium into channels so paid and organic never get mixed."""
from __future__ import annotations

PAID_MEDIUMS = {"cpc", "ppc", "paidsearch", "paid_search", "paid-search", "paid",
                "paid_social", "paidsocial", "paid-social", "display", "cpm", "cpv",
                "banner", "retargeting", "remarketing"}


def classify(source: str, medium: str) -> str:
    s = (source or "").strip().lower()
    m = (medium or "").strip().lower()
    if s == "google" and m in {"cpc", "ppc", "paidsearch", "paid_search"}:
        return "google_ads"  # only GA4 traffic comparable to Google Ads
    if m in PAID_MEDIUMS or m.startswith("paid"):
        return "paid_other"  # Bing, paid social and other paid platforms
    if m == "organic":
        return "organic_search"
    if s == "(direct)" or m in {"(none)", "none", ""}:
        return "direct"
    if m in {"email", "e-mail", "newsletter"}:
        return "email"
    if m == "referral":
        return "referral"
    if m in {"social", "organic_social", "social-network"}:
        return "organic_social"
    return "other"


def is_paid(channel: str) -> bool:
    return channel in {"google_ads", "paid_other"}


CHANNEL_NOTES = {
    "google_ads": "google / cpc (and similar): traffic from Google Ads. Compare this, and only "
                  "this, against Google Ads conversions.",
    "paid_other": "Paid traffic not from Google Ads (e.g. Bing, paid social).",
    "organic_search": "Unpaid search traffic.",
    "direct": "(direct) / (none).",
    "email": "Email / newsletter.",
    "referral": "Referral links.",
    "organic_social": "Unpaid social.",
    "other": "Anything not matched by the rules above.",
}
