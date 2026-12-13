"""Data and analysis tools, permissions, evidence, paid and organic split and unseen data."""
import pytest

from app.data_access import ClientContext, DataStore
from app.tools.base import ToolContext
from app.tools.changes import categorize, map_to_campaign
from app.tools.registry import TOOLS, run_tool, tool_schemas

SEARCH = {"campaign_type": ["SEARCH"]}

# One valid call per tool so every tool is checked the same way.
CALLS = {
    "get_client_profile": {},
    "ads_campaign_metrics": {"period": "last_week", "group_by": ["campaign"]},
    "ads_keyword_metrics": {"period": "last_week", "group_by": ["keyword"]},
    "ads_change_history": {},
    "ga4_source_medium": {"period": "last_week"},
    "ga4_landing_page": {"period": "last_week", "group_by": ["landing_page"]},
    "compare_periods": {"dataset": "ads_campaign_daily", "current_period": "last_week",
                        "group_by": ["campaign"]},
    "decompose_cpa_change": {"current_period": "last_week"},
    "crosscheck_ads_vs_ga4": {"current_period": "last_week"},
}


def ctx_for(base, client):
    return ToolContext(DataStore(ClientContext.open(client, base)))


def test_every_tool_has_a_valid_schema():
    names = {s["function"]["name"] for s in tool_schemas()}
    assert names == set(TOOLS)
    for s in tool_schemas():
        assert "client_id" in s["function"]["parameters"]["properties"]


# Permissions

@pytest.mark.parametrize("tool", list(TOOLS))
def test_every_tool_refuses_another_client(sample_dir, tool):
    ctx = ctx_for(sample_dir, "acme")
    args = dict(CALLS.get(tool, {}), client_id="globex")
    r = run_tool(ctx, tool, args)
    assert r["error_type"] == "permission_denied"
    assert "globex" not in r["error"]
    assert ctx.evidence.all() == []  # a refused call leaves no evidence


@pytest.mark.parametrize("tool", list(CALLS))
def test_every_tool_accepts_own_client_id(sample_dir, tool):
    r = run_tool(ctx_for(sample_dir, "acme"), tool, dict(CALLS[tool], client_id="acme"))
    assert "error" not in r, r


def test_no_tool_output_mentions_other_clients(sample_dir):
    ctx = ctx_for(sample_dir, "acme")
    blob = str([run_tool(ctx, t, a) for t, a in CALLS.items()])
    for other in ("globex", "initech", "INITECH-CANARY"):
        assert other not in blob


# Evidence

def test_evidence_records_params_query_and_rows(sample_dir):
    ctx = ctx_for(sample_dir, "acme")
    r = run_tool(ctx, "ads_campaign_metrics", {"period": "last_week", "filters": SEARCH})
    ev = ctx.evidence.get(r["evidence_id"])
    assert ev.tool == "ads_campaign_metrics"
    assert ev.params["period"]["start"] == "2026-11-30"  # real dates, not period names
    assert "campaign_type IN ('SEARCH')" in ev.query
    ids = ev.sources["ads_campaign_daily"]
    assert ids and all(i.startswith("acme-adscamp-") for i in ids)
    assert len(ids) == 3 * 2 * 7  # three campaigns times two devices times seven days
    assert r["result"]["total"]["cost_per_conversion"] in ev.numbers()


def test_evidence_ids_increase_and_errors_are_not_recorded(sample_dir):
    ctx = ctx_for(sample_dir, "acme")
    assert run_tool(ctx, "get_client_profile", {})["evidence_id"] == "E1"
    assert "error" in run_tool(ctx, "ads_campaign_metrics", {"period": "next_year"})
    assert run_tool(ctx, "ads_change_history", {})["evidence_id"] == "E2"


def test_evidence_store_round_trips(sample_dir):
    from app.evidence import EvidenceStore
    ctx = ctx_for(sample_dir, "acme")
    run_tool(ctx, "decompose_cpa_change", {"current_period": "last_week"})
    again = EvidenceStore.from_list(ctx.evidence.to_list())
    assert again.get("E1").result == ctx.evidence.get("E1").result


# Input errors are explicit

@pytest.mark.parametrize("tool,args,msg", [
    ("ads_campaign_metrics", {"period": "last_week", "filters": {"campaign": ["Nope"]}}, "Available"),
    ("ads_campaign_metrics", {"start": "2027-01-01", "end": "2027-01-07"}, "No data"),
    ("ads_campaign_metrics", {"period": "last_week", "group_by": ["landing_page"]}, "Cannot group"),
    ("ads_campaign_metrics", {"period": "last_week", "bogus": 1}, "Unknown argument"),
    ("compare_periods", {"dataset": "ads_campaign_daily", "current_period": "last_week",
                         "previous_start": "2026-12-01", "previous_end": "2026-12-07"}, ""),
    ("change_impact", {"change_event_id": "nope"}, "No change event"),
    ("nonexistent_tool", {}, "Unknown tool"),
])
def test_bad_requests_return_clear_errors(sample_dir, tool, args, msg):
    r = run_tool(ctx_for(sample_dir, "acme"), tool, args)
    assert r["error_type"] == "invalid_request" and msg in r["error"]


# Paid versus organic

def test_ga4_never_mixes_paid_and_non_paid(sample_dir):
    ctx = ctx_for(sample_dir, "acme")
    r = run_tool(ctx, "ga4_source_medium", {"period": "last_week"})["result"]
    assert "total" not in r and set(r["totals_by_paid"]) == {"paid", "non_paid"}
    assert r["group_by"] == ["channel"] and "split by channel" in r["notes"][0]
    c = run_tool(ctx, "compare_periods", {"dataset": "ga4_landing_page",
                                          "current_period": "last_week",
                                          "group_by": ["landing_page"]})["result"]
    assert "channel" in c["group_by"] and "total" not in c


# Change history

@pytest.mark.parametrize("ev,cat", [
    ({"resource_type": "CONVERSION_ACTION", "change_type": "COUNTING_TYPE"}, "tracking"),
    ({"resource_type": "CAMPAIGN", "change_type": "ATTRIBUTION_MODEL"}, "tracking"),
    ({"resource_type": "CAMPAIGN_BUDGET", "change_type": "DAILY_BUDGET"}, "budget"),
    ({"resource_type": "CAMPAIGN", "change_type": "BIDDING_STRATEGY"}, "bidding"),
    ({"resource_type": "AD_GROUP", "change_type": "CPC_BID"}, "bidding"),
    ({"resource_type": "NEGATIVE_KEYWORD", "change_type": "KEYWORD_ADDED"}, "keywords"),
    ({"resource_type": "AD", "change_type": "FINAL_URL"}, "landing_page"),
    ({"resource_type": "AD", "change_type": "AD_COPY"}, "ads"),
    ({"resource_type": "CAMPAIGN", "change_type": "STATUS_CHANGED"}, "status"),
    ({"resource_type": "WIDGET", "change_type": "SOMETHING_NEW"}, "other"),
])
def test_categorize(ev, cat):
    assert categorize(ev) == cat


def test_map_to_campaign():
    names = ["Search - Brand", "Search - Generic", "Display - Remarketing"]
    assert map_to_campaign({"resource_name": "Search - Brand", "resource_type": "CAMPAIGN",
                            "change_type": "X"}, names) == ("Search - Brand", "exact")
    assert map_to_campaign({"resource_name": "Generic RSA #1", "resource_type": "AD",
                            "change_type": "FINAL_URL"}, names) == ("Search - Generic", "inferred")
    assert map_to_campaign({"resource_name": "Purchase", "resource_type": "CONVERSION_ACTION",
                            "change_type": "COUNTING_TYPE"}, names) == (None, "account")
    assert map_to_campaign({"resource_name": "Search ad 1", "resource_type": "AD",
                            "change_type": "AD_COPY"}, names) == (None, "unmapped")


def test_change_history_uses_account_local_dates(sample_dir):
    r = run_tool(ctx_for(sample_dir, "acme"), "ads_change_history", {"period": "last_week"})
    for e in r["result"]["events"]:
        assert "2026-11-30" <= e["local_date"] <= "2026-12-06"
        assert e["weekday"] and e["category"]


# Cross check

def test_crosscheck_finds_a_measurement_shift(sample_dir):
    """Globex Ads to GA4 ratio shifts on the day of a tracking edit."""
    r = run_tool(ctx_for(sample_dir, "globex"), "crosscheck_ads_vs_ga4",
                 {"current_period": "last_week"})["result"]
    shift = r["ratio_check"]["sustained_shift"]
    assert shift and shift["from_date"] == r["tracking_changes_in_window"][0]["local_date"]
    assert any("shifted" in f for f in r["flags"])


def test_crosscheck_quiet_when_systems_agree(sample_dir):
    r = run_tool(ctx_for(sample_dir, "acme"), "crosscheck_ads_vs_ga4",
                 {"current_period": "last_week"})["result"]
    assert r["ratio_check"]["sustained_shift"] is None and r["flags"] == []


def test_crosscheck_follows_shifted_dates(tmp_fixtures):
    base = tmp_fixtures(rename={"globex": "gx"}, shift_days=35, scale=2.0)
    r = run_tool(ctx_for(base, "gx"), "crosscheck_ads_vs_ga4",
                 {"current_period": "last_week"})["result"]
    assert r["ratio_check"]["sustained_shift"]["from_date"] == "2027-01-05"


# Change impact

def test_change_impact_control_excludes_changed_campaigns(sample_dir):
    ctx = ctx_for(sample_dir, "acme")
    events = run_tool(ctx, "ads_change_history", {"period": "last_week",
                                                  "categories": ["budget"]})["result"]["events"]
    r = run_tool(ctx, "change_impact", {"change_event_id": events[0]["change_event_id"]})["result"]
    changed = {o["campaign"] for o in r["other_changes_in_window"] if o["campaign"]}
    assert changed and not (changed & set(r["control"]["campaigns"]))
    assert r["windows"]["before"]["days"] == r["windows"]["after"]["days"]


def test_change_impact_flags_same_day_changes(sample_dir):
    ctx = ctx_for(sample_dir, "globex")
    events = run_tool(ctx, "ads_change_history", {"categories": ["tracking"]})["result"]["events"]
    r = run_tool(ctx, "change_impact", {"change_event_id": events[-1]["change_event_id"]})["result"]
    assert "confounded" in r
    assert r["scope"].startswith("whole account")


# Unseen data

def test_all_tools_run_on_mutated_data(tmp_fixtures):
    base = tmp_fixtures(rename={"acme": "new-client"}, shift_days=-17, scale=1.9)
    ctx = ctx_for(base, "new-client")
    for tool, args in CALLS.items():
        r = run_tool(ctx, tool, args)
        assert "error" not in r, (tool, r)
    first_change = run_tool(ctx, "ads_change_history", {})["result"]["events"][3]
    assert "error" not in run_tool(ctx, "change_impact",
                                   {"change_event_id": first_change["change_event_id"]})
