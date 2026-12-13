"""The cost per conversion split must add up exactly and be right on a small hand checked case."""
import json
import random

import pytest

from app.data_access import ClientContext, DataStore
from app.metrics import round_preserving_sum
from app.tools.base import ToolContext
from app.tools.registry import run_tool

SEARCH = {"campaign_type": ["SEARCH"]}


def ctx_for(base, client):
    return ToolContext(DataStore(ClientContext.open(client, base)))


def cents(x):
    return round(x * 100)


def assert_adds_up(res):
    r = res["result"]
    total = r["change"]["total_change"]
    assert cents(sum(c["value"] for c in r["components"])) == cents(total)
    # Total comes from unrounded figures so it is within a cent of the shown difference.
    assert abs(cents(r["current"]["cost_per_conversion"] - r["previous"]["cost_per_conversion"])
               - cents(total)) <= 1
    assert sum(cents(s["contribution"]) for s in r["segments"]) == cents(total)
    if r["overall_split"]:
        o = r["overall_split"]
        assert cents(o["cpc_effect"]) + cents(o["conversion_rate_effect"]) == cents(total)
    if total:
        assert round(sum(c["share_of_change_pct"] for c in r["components"]), 1) == 100.0


# Rounding helper

def test_round_preserving_sum_random():
    rng = random.Random(7)
    for _ in range(2000):
        vals = [rng.uniform(-50, 50) for _ in range(rng.randint(1, 30))]
        parts, total = round_preserving_sum(vals, 2)
        assert sum(cents(p) for p in parts) == cents(total) == round(sum(vals) * 100)
        target = round(sum(vals), 2) + rng.choice([-0.01, 0, 0.01])  # fixed total case
        parts, total = round_preserving_sum(vals, 2, target=target)
        assert sum(cents(p) for p in parts) == cents(target)


# Adds up on real data

@pytest.mark.parametrize("client", ["acme", "globex", "initech"])
@pytest.mark.parametrize("by", [["campaign"], ["device"], ["campaign", "device"], ["keyword"],
                                ["match_type", "device"]])
def test_components_add_up_on_samples(sample_dir, client, by):
    res = run_tool(ctx_for(sample_dir, client), "decompose_cpa_change",
                   {"current_period": "last_week", "filters": SEARCH if "keyword" not in by
                    and "match_type" not in by else None, "by": by})
    assert "error" not in res, res
    assert_adds_up(res)


@pytest.mark.parametrize("period", ["last_7_days", "last_28_days", "last_week"])
def test_components_add_up_on_mutated_data(tmp_fixtures, period):
    base = tmp_fixtures(rename={"globex": "g2"}, shift_days=11, scale=0.37)
    ctx = ctx_for(base, "g2")
    for by in (["campaign"], ["campaign", "device"], ["keyword"]):
        res = run_tool(ctx, "decompose_cpa_change", {"current_period": period, "by": by})
        assert "error" not in res, res
        assert_adds_up(res)


def test_previous_period_outside_data_is_refused(tmp_fixtures):
    # Shifted data leaves the earlier window partly outside the data, so it is refused.
    base = tmp_fixtures(shift_days=11)
    r = run_tool(ctx_for(base, "acme"), "decompose_cpa_change", {"current_period": "last_month"})
    assert r["error_type"] == "invalid_request" and "partly covered" in r["error"]


def test_scaling_does_not_change_cpa_change_pct(sample_dir, tmp_fixtures):
    a = run_tool(ctx_for(sample_dir, "acme"), "decompose_cpa_change",
                 {"current_period": "last_week", "filters": SEARCH})
    b = run_tool(ctx_for(tmp_fixtures(scale=3.0), "acme"), "decompose_cpa_change",
                 {"current_period": "last_week", "filters": SEARCH})
    assert abs(a["result"]["change"]["total_change_pct"]
               - b["result"]["change"]["total_change_pct"]) <= 0.2


# Hand checked case

def write_client(base, client, camp_rows):
    """Small client folder with hand written campaign rows."""
    d = base / client
    d.mkdir(parents=True)
    dates = sorted({r["date"] for r in camp_rows})
    meta = {"client_id": client, "client_name": "T", "currency": "USD", "timezone": "UTC",
            "data_start": dates[0], "data_end": dates[-1]}
    (d / "meta.json").write_text(json.dumps(meta))
    rows = []
    for i, r in enumerate(camp_rows):
        rows.append({"row_id": f"{client}-c-{i}", "campaign_id": hash(r["campaign_name"]) % 1000,
                     "campaign_type": "SEARCH", "device": "DESKTOP", "impressions": 1000,
                     "conversions_value": 0, "search_impression_share": None,
                     "search_budget_lost_impression_share": None,
                     "search_rank_lost_impression_share": None, **r})
    (d / "ads_campaign_daily.json").write_text(json.dumps({"client_id": client, "rows": rows}))
    for f in ("ads_keyword_daily", "ads_change_history", "ga4_landing_page"):
        (d / f"{f}.json").write_text(json.dumps({"client_id": client, "rows": []}))
    ga = [{"row_id": f"{client}-g-{i}", "date": dt, "session_source": "google",
           "session_medium": "cpc", "sessions": 10, "total_users": 9, "engaged_sessions": 5,
           "key_event_conversions": 1, "purchase_revenue": 0} for i, dt in enumerate(dates)]
    (d / "ga4_source_medium.json").write_text(json.dumps({"client_id": client, "rows": ga}))


def test_hand_checked_only_the_mover_is_charged(tmp_path):
    # Only A's conversions moved, so A's conversions get the whole change.
    rows = [
        {"date": "2026-01-05", "campaign_name": "A", "clicks": 100, "cost": 100, "conversions": 10},
        {"date": "2026-01-05", "campaign_name": "B", "clicks": 50, "cost": 100, "conversions": 5},
        {"date": "2026-01-06", "campaign_name": "A", "clicks": 100, "cost": 100, "conversions": 5},
        {"date": "2026-01-06", "campaign_name": "B", "clicks": 50, "cost": 100, "conversions": 5},
    ]
    write_client(tmp_path, "t", rows)
    res = run_tool(ctx_for(tmp_path, "t"), "decompose_cpa_change",
                   {"current_start": "2026-01-06", "current_end": "2026-01-06"})
    comp = {(c["segment"], c["effect"]): c["value"] for c in res["result"]["components"]}
    assert res["result"]["change"]["total_change"] == 6.67
    assert comp[("A", "conversions")] == 6.67
    assert comp[("A", "spend")] == comp[("B", "spend")] == comp[("B", "conversions")] == 0.0
    assert_adds_up(res)


def test_hand_checked_budget_cut_is_charged_to_the_cut_campaign(tmp_path):
    # Cheap Brand campaign has its budget halved, its own cost per conversion stays the same but the blend gets worse.
    rows = [
        {"date": "2026-01-05", "campaign_name": "Brand", "clicks": 200, "cost": 100, "conversions": 20},
        {"date": "2026-01-05", "campaign_name": "Generic", "clicks": 300, "cost": 300, "conversions": 10},
        {"date": "2026-01-06", "campaign_name": "Brand", "clicks": 100, "cost": 50, "conversions": 10},
        {"date": "2026-01-06", "campaign_name": "Generic", "clicks": 300, "cost": 300, "conversions": 10},
    ]
    write_client(tmp_path, "t", rows)
    r = run_tool(ctx_for(tmp_path, "t"), "decompose_cpa_change",
                 {"current_start": "2026-01-06", "current_end": "2026-01-06"})["result"]
    comp = {(c["segment"], c["effect"]): c["value"] for c in r["components"]}
    assert r["change"]["total_change"] == 4.17
    assert comp[("Brand", "spend")] == -2.08 and comp[("Brand", "conversions")] == 6.25
    seg = {x["segment"]: x["contribution"] for x in r["segments"]}
    assert seg == {"Brand": 4.17, "Generic": 0.0}


def test_segment_with_no_conversions(tmp_path):
    rows = [
        {"date": "2026-01-05", "campaign_name": "A", "clicks": 100, "cost": 100, "conversions": 10},
        {"date": "2026-01-05", "campaign_name": "New", "clicks": 10, "cost": 0, "conversions": 0},
        {"date": "2026-01-06", "campaign_name": "A", "clicks": 100, "cost": 100, "conversions": 10},
        {"date": "2026-01-06", "campaign_name": "New", "clicks": 10, "cost": 50, "conversions": 0},
    ]
    write_client(tmp_path, "t", rows)
    r = run_tool(ctx_for(tmp_path, "t"), "decompose_cpa_change",
                 {"current_start": "2026-01-06", "current_end": "2026-01-06"})
    comp = {(c["segment"], c["effect"]): c["value"] for c in r["result"]["components"]}
    assert comp[("New", "spend")] == 5.0  # extra cost spread over the conversions
    assert_adds_up(r)


def test_zero_conversions_overall_is_an_error(tmp_path):
    rows = [{"date": "2026-01-05", "campaign_name": "A", "clicks": 1, "cost": 5, "conversions": 0},
            {"date": "2026-01-06", "campaign_name": "A", "clicks": 1, "cost": 5, "conversions": 1}]
    write_client(tmp_path, "t", rows)
    r = run_tool(ctx_for(tmp_path, "t"), "decompose_cpa_change",
                 {"current_start": "2026-01-06", "current_end": "2026-01-06"})
    assert r["error_type"] == "invalid_request" and "undefined" in r["error"]


def test_acme_budget_cut_gets_its_share(sample_dir):
    """Brand and Generic shares on the sample data match the hand checked numbers."""
    r = run_tool(ctx_for(sample_dir, "acme"), "decompose_cpa_change",
                 {"current_period": "last_week", "filters": SEARCH})["result"]
    seg = {x["segment"]: x["contribution"] for x in r["segments"]}
    assert r["change"]["total_change"] == 4.84 and r["change"]["total_change_pct"] == 37.4
    assert seg["Search - Brand"] >= 2.0 and seg["Search - Generic"] <= 2.7


# Attribute change

def _acme_attribution_ctx(sample_dir):
    ctx = ctx_for(sample_dir, "acme")
    d = run_tool(ctx, "decompose_cpa_change", {"current_period": "last_week", "filters": SEARCH})
    for e in ("acme-chg-0010", "acme-chg-0011", "acme-chg-0012"):
        run_tool(ctx, "change_impact", {"change_event_id": e})
    ids = {(c["segment"], c["effect"]): c["id"] for c in d["result"]["components"]}
    return ctx, d["evidence_id"], ids


def test_attribution_adds_up_and_names_unassigned(sample_dir):
    ctx, did, ids = _acme_attribution_ctx(sample_dir)
    a = run_tool(ctx, "attribute_change", {"decomposition_evidence_id": did, "causes": [
        {"label": "Generic bidding", "status": "supported", "change_event_id": "acme-chg-0010",
         "component_ids": [ids[("Search - Generic", "spend")], ids[("Search - Generic", "conversions")]]},
        {"label": "Brand budget cut", "status": "supported", "change_event_id": "acme-chg-0011",
         "component_ids": [ids[("Search - Brand", "spend")], ids[("Search - Brand", "conversions")]]},
        {"label": "Negative keyword", "status": "ruled_out", "change_event_id": "acme-chg-0012"}]})
    r = a["result"]
    assert sum(cents(c["contribution"]) for c in r["causes"]) + \
        cents(r["not_assigned"]["contribution"]) == cents(r["total_change"])
    assert {c["segment"] for c in r["not_assigned"]["components"]} == {"Search - Competitor"}
    assert r["residual"] == 0.0 and "Not assigned to a cause" in r["table_markdown"]
    assert "| Brand budget cut | Supported | 2.15" in r["table_markdown"]


@pytest.mark.parametrize("make_causes,msg", [
    (lambda i: [{"label": "x", "status": "supported", "change_event_id": "acme-chg-0010",
                 "component_ids": [i[("Search - Generic", "spend")]]},
                {"label": "y", "status": "supported", "change_event_id": "acme-chg-0010",
                 "component_ids": [i[("Search - Generic", "spend")]]}], "both"),
    (lambda i: [{"label": "x", "status": "ruled_out", "component_ids": ["c1"]}], "ruled_out"),
    (lambda i: [{"label": "x", "status": "probably", "component_ids": ["c1"]}], "status"),
    (lambda i: [{"label": "x", "status": "cannot_be_determined", "component_ids": ["c999"]}], "No component"),
    (lambda i: [{"label": "x", "status": "cannot_be_determined", "evidence_ids": ["E77"]}], "E77"),
    # Ruling out the Brand budget cut is refused by the evidence.
    (lambda i: [{"label": "Brand cut", "status": "ruled_out", "change_event_id": "acme-chg-0011"}],
     "suggests supported"),
    # Normal variance as a supported cause is refused since there is no change event.
    (lambda i: [{"label": "Normal variance", "status": "supported"}], "needs the change event"),
    # A downgrade needs a reason.
    (lambda i: [{"label": "Generic", "status": "cannot_be_determined",
                 "change_event_id": "acme-chg-0010"}], "give the reason"),
    # A campaign change cannot take another campaign's parts.
    (lambda i: [{"label": "Generic", "status": "supported", "change_event_id": "acme-chg-0010",
                 "component_ids": [i[("Search - Brand", "conversions")]]}], "belong to other segments"),
    # An event needs its impact check first.
    (lambda i: [{"label": "Old ad copy", "status": "ruled_out", "change_event_id": "acme-chg-0009"}],
     "run change_impact"),
])
def test_attribution_rejects_bad_input(sample_dir, make_causes, msg):
    ctx, did, ids = _acme_attribution_ctx(sample_dir)
    r = run_tool(ctx, "attribute_change", {"decomposition_evidence_id": did,
                                           "causes": make_causes(ids)})
    assert r["error_type"] == "invalid_request" and msg in r["error"], r


def test_account_wide_cause_cannot_take_some_campaigns(sample_dir):
    """The Globex counting change hit every campaign so it is not split by campaign."""
    ctx = ctx_for(sample_dir, "globex")
    d = run_tool(ctx, "decompose_cpa_change", {"current_period": "last_week", "filters": SEARCH})
    run_tool(ctx, "change_impact", {"change_event_id": "globex-chg-0008"})
    brand = [c["id"] for c in d["result"]["components"] if c["segment"] == "Search - Brand"]
    r = run_tool(ctx, "attribute_change", {"decomposition_evidence_id": d["evidence_id"], "causes": [
        {"label": "Counting change", "status": "supported", "change_event_id": "globex-chg-0008",
         "component_ids": brand}]})
    assert "account-wide" in r["error"]


def test_account_wide_cause_row_says_not_split(sample_dir):
    ctx = ctx_for(sample_dir, "globex")
    d = run_tool(ctx, "decompose_cpa_change", {"current_period": "last_week", "filters": SEARCH})
    run_tool(ctx, "change_impact", {"change_event_id": "globex-chg-0008"})
    r = run_tool(ctx, "attribute_change", {"decomposition_evidence_id": d["evidence_id"], "causes": [
        {"label": "Counting change", "status": "supported", "change_event_id": "globex-chg-0008"}]})
    table = r["result"]["table_markdown"]
    assert "| Counting change | Supported | not split by campaign" in table
    from app.verifier import verify
    assert verify("**Causes**\n\n" + table, ctx.evidence, ctx.profile).ok


@pytest.mark.parametrize("status,cat,contrib,total,direction,downgrade", [
    ("supported", "bidding", 2.60, 4.84, +1, False),  # agrees
    ("supported", "bidding", 0.10, 4.84, +1, True),  # share too small
    ("supported", "bidding", -1.00, 4.84, +1, True),  # opposite directions
    ("supported", "budget", 2.15, 4.84, -1, False),  # budget works through volume so only size counts
    ("ruled_out", "bidding", 0.0, 4.84, +1, False),  # only supported labels are checked here
])
def test_consistency_check(status, cat, contrib, total, direction, downgrade):
    from app.tools.analysis import consistency_check
    assert (consistency_check(status, cat, contrib, total, direction) is not None) is downgrade


def test_consistency_reason_states_the_numbers():
    """A tiny effect against the control is reported as too small, with the numbers."""
    from app.tools.analysis import consistency_check
    small = consistency_check("supported", "landing_page", 3.32, 16.90, -1, -0.9, True)
    assert "only -0.9 points" in small and "relative to the control" in small
    assert "19.6% share" in small and "opposite" not in small
    big = consistency_check("supported", "bidding", 2.60, 4.84, -1, -25.0, False)
    assert "opposite directions" in big and "-25.0 points" in big and "53.7%" in big


def test_ruled_out_change_on_an_unexplained_campaign_is_downgraded(sample_dir):
    """If nothing explains Brand's share, a Brand change cannot be ruled out."""
    ctx, did, ids = _acme_attribution_ctx(sample_dir)
    run_tool(ctx, "change_impact", {"change_event_id": "acme-chg-0009"})
    r = run_tool(ctx, "attribute_change", {"decomposition_evidence_id": did, "causes": [
        {"label": "Generic bidding", "status": "supported", "change_event_id": "acme-chg-0010",
         "component_ids": [ids[("Search - Generic", "spend")], ids[("Search - Generic", "conversions")]]},
        {"label": "Brand ad copy", "status": "ruled_out", "change_event_id": "acme-chg-0009"}]})["result"]
    assert r["consistency_downgrades"][0]["label"] == "Brand ad copy"
    assert "| Brand ad copy | Cannot be determined |" in r["table_markdown"]
    # With the budget cut explaining Brand, ruled out stands.
    ok = run_tool(ctx, "attribute_change", {"decomposition_evidence_id": did, "causes": [
        {"label": "Brand budget", "status": "supported", "change_event_id": "acme-chg-0011",
         "component_ids": [ids[("Search - Brand", "spend")], ids[("Search - Brand", "conversions")]]},
        {"label": "Brand ad copy", "status": "ruled_out", "change_event_id": "acme-chg-0009"}]})["result"]
    assert ok["consistency_downgrades"] == []


def test_attribution_needs_a_decomposition(sample_dir):
    ctx = ctx_for(sample_dir, "acme")
    e = run_tool(ctx, "get_client_profile", {})["evidence_id"]
    r = run_tool(ctx, "attribute_change", {"decomposition_evidence_id": e, "causes": []})
    assert "not a decompose_cpa_change" in r["error"]
