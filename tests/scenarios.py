"""Sample clients with only one cause left in the data, so the right verdict is known."""
from __future__ import annotations

import json
import shutil
from datetime import date, timedelta
from pathlib import Path

SAMPLE = Path(__file__).resolve().parent.parent / "fixtures"
CUR = ("2026-11-30", "2026-12-06")


def _shift(d: str, days: int) -> str:
    return (date.fromisoformat(d) + timedelta(days=days)).isoformat()


def _load(path: Path) -> dict:
    return json.loads(path.read_text())


def _save(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data))


def _copy(client: str, dest: Path) -> Path:
    out = dest / client
    shutil.copytree(SAMPLE / client, out)
    return out


def _replace_week_with_previous(rows: list[dict], keep, change=None, tag="x") -> list[dict]:
    """Replace matching current week rows with last week's rows shifted by seven days."""
    in_cur = lambda r: CUR[0] <= r["date"] <= CUR[1]  # noqa: E731
    prev = [r for r in rows if keep(r) and _shift(r["date"], 7) >= CUR[0] and _shift(r["date"], 7) <= CUR[1]]
    out = [r for r in rows if not (keep(r) and in_cur(r))]
    for r in prev:
        n = dict(r, date=_shift(r["date"], 7), row_id=f"{r['row_id']}-{tag}")
        out.append(change(n) if change else n)
    return sorted(out, key=lambda r: (r["date"], r["row_id"]))


def brand_only(dest: Path) -> Path:
    d = _copy("acme", dest)
    generic = lambda r: r.get("campaign_name") == "Search - Generic"  # noqa: E731
    for f in ("ads_campaign_daily.json", "ads_keyword_daily.json"):
        data = _load(d / f)
        data["rows"] = _replace_week_with_previous(data["rows"], generic, tag="gen")
        _save(d / f, data)
    ch = _load(d / "ads_change_history.json")
    ch["rows"] = [e for e in ch["rows"] if e["change_event_id"] not in ("acme-chg-0010", "acme-chg-0012")]
    _save(d / "ads_change_history.json", ch)
    return dest


def tracking_only(dest: Path) -> Path:
    d = _copy("globex", dest)
    everything = lambda r: True  # noqa: E731

    def counted_less(r):
        r = dict(r)
        r["conversions"] = round(r["conversions"] * 0.75, 2)
        r["conversions_value"] = round(r.get("conversions_value", 0) * 0.75, 2)
        return r
    for f in ("ads_campaign_daily.json", "ads_keyword_daily.json"):
        data = _load(d / f)
        data["rows"] = _replace_week_with_previous(data["rows"], everything, counted_less, tag="cnt")
        _save(d / f, data)
    for f in ("ga4_source_medium.json", "ga4_landing_page.json"):
        data = _load(d / f)
        data["rows"] = _replace_week_with_previous(data["rows"], everything, tag="flat")
        _save(d / f, data)
    ch = _load(d / "ads_change_history.json")
    ch["rows"] = [e for e in ch["rows"] if e["change_event_id"] != "globex-chg-0009"]
    _save(d / "ads_change_history.json", ch)
    return dest


def bidding_only(dest: Path) -> Path:
    """Acme with the Brand budget cut undone, only the Generic bidding change is left."""
    d = _copy("acme", dest)
    brand = lambda r: r.get("campaign_name") == "Search - Brand"  # noqa: E731
    for f in ("ads_campaign_daily.json", "ads_keyword_daily.json"):
        data = _load(d / f)
        data["rows"] = _replace_week_with_previous(data["rows"], brand, tag="brand")
        _save(d / f, data)
    ch = _load(d / "ads_change_history.json")
    ch["rows"] = [e for e in ch["rows"] if e["change_event_id"] != "acme-chg-0011"]
    _save(d / "ads_change_history.json", ch)
    return dest


def landing_page_only(dest: Path) -> Path:
    """Globex without the counting change, only the landing page change is left."""
    d = _copy("globex", dest)
    in_cur = lambda r: CUR[0] <= r["date"] <= CUR[1]  # noqa: E731
    prev = ("2026-11-23", "2026-11-29")
    in_prev = lambda r: prev[0] <= r["date"] <= prev[1]  # noqa: E731
    ga = _load(d / "ga4_source_medium.json")["rows"]
    gads = [r for r in ga if (r["session_source"], r["session_medium"]) == ("google", "cpc")]
    camp = _load(d / "ads_campaign_daily.json")
    ads_prev = sum(r["conversions"] for r in camp["rows"] if in_prev(r))
    ads_cur = sum(r["conversions"] for r in camp["rows"] if in_cur(r))
    ga_prev = sum(r["key_event_conversions"] for r in gads if in_prev(r))
    ga_cur = sum(r["key_event_conversions"] for r in gads if in_cur(r))
    factor = (ads_prev / ga_prev) * ga_cur / ads_cur  # undo the counting effect

    def scaled(r):
        if in_cur(r):
            r = dict(r, conversions=round(r["conversions"] * factor, 2),
                     conversions_value=round(r.get("conversions_value", 0) * factor, 2))
        return r
    for f in ("ads_campaign_daily.json", "ads_keyword_daily.json"):
        data = _load(d / f)
        data["rows"] = [scaled(r) for r in data["rows"]]
        _save(d / f, data)
    ch = _load(d / "ads_change_history.json")
    ch["rows"] = [e for e in ch["rows"] if e["change_event_id"] != "globex-chg-0008"]
    _save(d / "ads_change_history.json", ch)
    return dest


def no_change(dest: Path) -> Path:
    """Acme where last week repeats the week before and nothing was changed."""
    d = _copy("acme", dest)
    everything = lambda r: True  # noqa: E731
    for f in ("ads_campaign_daily.json", "ads_keyword_daily.json", "ga4_source_medium.json",
              "ga4_landing_page.json"):
        data = _load(d / f)
        data["rows"] = _replace_week_with_previous(data["rows"], everything, tag="same")
        _save(d / f, data)
    ch = _load(d / "ads_change_history.json")
    ch["rows"] = [e for e in ch["rows"] if e["timestamp_utc"][:10] < "2026-11-23"]
    _save(d / "ads_change_history.json", ch)
    return dest


def two_changes_one_campaign(dest: Path, days_apart: int) -> Path:
    """Acme with the negative keyword edit moved a set number of days after the bidding change."""
    d = _copy("acme", dest)
    ch = _load(d / "ads_change_history.json")
    for e in ch["rows"]:
        if e["change_event_id"] == "acme-chg-0012":
            e["timestamp_utc"] = f"{_shift('2026-12-01', days_apart)}T16:00:00Z"
    _save(d / "ads_change_history.json", ch)
    return dest
