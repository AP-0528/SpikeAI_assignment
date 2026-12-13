"""The client profile comes from the data so it adapts to any client and date range."""
import json
from datetime import date

from app.data_access import ClientContext, DataStore
from app.profile import build_profile


def _profile(base, client):
    return build_profile(DataStore(ClientContext.open(client, base)))


def test_sample_profile(sample_dir):
    p = _profile(sample_dir, "acme")
    assert p["periods"]["last_week"]["start"] == "2026-11-30"
    assert p["periods"]["week_before_last"]["end"] == "2026-11-29"
    assert "SEARCH" in p["campaign_types"]
    assert p["change_history"]["count"] > 0
    channels = {(s["source"], s["medium"]): s["channel"] for s in p["ga4_source_mediums"]}
    assert channels[("google", "cpc")] == "google_ads"
    assert channels[("google", "organic")] == "organic_search"
    assert p["data_quality_notes"] == []


def test_every_sample_client_builds(sample_dir):
    for c in ("acme", "globex", "initech"):
        assert _profile(sample_dir, c)["client_id"] == c


def test_shifted_renamed_scaled_data(tmp_fixtures):
    # Data now ends on a Wednesday so last week moves back a week.
    base = tmp_fixtures(rename={"acme": "zeta"}, shift_days=3, scale=1.7)
    p = _profile(base, "zeta")
    lw = p["periods"]["last_week"]
    assert p["client_id"] == "zeta"
    assert (lw["start"], lw["end"]) == ("2026-11-30", "2026-12-06")
    assert date.fromisoformat(lw["start"]).weekday() == 0
    assert any("partial week" in n for n in p["data_quality_notes"])


def test_shift_by_whole_weeks(tmp_fixtures):
    base = tmp_fixtures(shift_days=-70)
    lw = _profile(base, "globex")["periods"]["last_week"]
    assert (lw["start"], lw["end"]) == ("2026-09-21", "2026-09-27")


def test_missing_day_is_flagged(copy_client):
    base = copy_client("acme")
    f = base / "acme" / "ads_campaign_daily.json"
    data = json.loads(f.read_text())
    data["rows"] = [r for r in data["rows"] if r["date"] != "2026-11-15"]
    f.write_text(json.dumps(data))
    notes = _profile(base, "acme")["data_quality_notes"]
    assert any("2026-11-15" in n for n in notes)


def test_meta_range_mismatch_uses_overlap(copy_client):
    base = copy_client("acme")
    f = base / "acme" / "meta.json"
    meta = json.loads(f.read_text())
    meta["data_end"] = "2026-12-20"  # claims more data than exists
    f.write_text(json.dumps(meta))
    p = _profile(base, "acme")
    assert p["periods"]["all_data"]["end"] == "2026-12-06"
    assert p["periods"]["last_week"]["end"] == "2026-12-06"
    assert any("meta.json says" in n for n in p["data_quality_notes"])
