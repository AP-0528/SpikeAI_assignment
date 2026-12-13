"""Planted cause scenarios so the label rules are tested on known stories."""
import pytest

from app.data_access import ClientContext, DataStore
from app.tools.base import ToolContext
from app.tools.registry import run_tool
from tests.scenarios import bidding_only, landing_page_only, no_change, two_changes_one_campaign

SEARCH = {"campaign_type": ["SEARCH"]}


def ctx_for(base, client):
    return ToolContext(DataStore(ClientContext.open(client, base)))


def suggested(ctx, event_id):
    return run_tool(ctx, "change_impact", {"change_event_id": event_id})["result"]["suggested_label"]


def test_bidding_only(tmp_path):
    """Only the Generic bidding change is left and it carries most of the change."""
    ctx = ctx_for(bidding_only(tmp_path / "fx"), "acme")
    r = run_tool(ctx, "decompose_cpa_change", {"current_period": "last_week", "filters": SEARCH})["result"]
    seg = {x["segment"]: x["contribution"] for x in r["segments"]}
    assert seg["Search - Generic"] >= 0.8 * r["change"]["total_change"]
    impact = run_tool(ctx, "change_impact", {"change_event_id": "acme-chg-0010"})["result"]
    assert "Search - Brand" in impact["control"]["campaigns"]
    assert impact["suggested_label"]["label"] == "supported"
    assert "control group" in impact["suggested_label"]["rule"]


def test_thin_control_falls_back_to_own_history(sample_dir):
    """Thin control for the Generic change, so the campaign's own history decides."""
    lab = suggested(ctx_for(sample_dir, "acme"), "acme-chg-0010")
    assert lab["label"] == "supported" and "own history" in lab["rule"]
    assert any("only" in r and "conversions" in r for r in lab["reasons"])


def test_single_campaign_account_gets_labels_from_own_history(sample_dir):
    """Initech has one campaign, so its change is judged against its own history."""
    lab = suggested(ctx_for(sample_dir, "initech"), "initech-chg-0002")
    assert lab["label"] == "ruled_out" and "own normal variation" in lab["rule"]


def test_landing_page_only(tmp_path):
    """Only the pricing page change is left, supported by GA4 with no measurement change."""
    ctx = ctx_for(landing_page_only(tmp_path / "fx"), "globex")
    assert suggested(ctx, "globex-chg-0009")["label"] == "supported"
    x = run_tool(ctx, "crosscheck_ads_vs_ga4", {"current_period": "last_week",
                                                "ads_filters": SEARCH})["result"]
    assert x["ratio_check"]["sustained_shift"] is None
    assert x["measurement_vs_real"].get("noise_only") is True
    assert not x["tracking_changes_in_window"]


def test_no_change(tmp_path):
    """Nothing moved and nothing changed, so nothing can be supported."""
    ctx = ctx_for(no_change(tmp_path / "fx"), "acme")
    d = run_tool(ctx, "decompose_cpa_change", {"current_period": "last_week", "filters": SEARCH})
    r = d["result"]
    assert r["change"]["total_change"] == 0.0
    assert r["history_check"]["larger_than_all_earlier"] is False
    x = run_tool(ctx, "crosscheck_ads_vs_ga4", {"current_period": "last_week"})["result"]
    assert x["flags"] == []
    events = run_tool(ctx, "ads_change_history", {"period": "last_week"})["result"]["events"]
    assert events == []
    refused = run_tool(ctx, "attribute_change", {"decomposition_evidence_id": d["evidence_id"],
                                                 "causes": [{"label": "Seasonality",
                                                             "status": "supported"}]})
    assert "needs the change event" in refused["error"]


def test_two_changes_same_campaign_same_day(tmp_path):
    ctx = ctx_for(two_changes_one_campaign(tmp_path / "fx", 0), "acme")
    for e in ("acme-chg-0010", "acme-chg-0012"):
        lab = suggested(ctx, e)
        assert lab["label"] == "cannot_be_determined" and "same day" in lab["rule"], (e, lab)


def test_two_changes_same_campaign_next_day(tmp_path):
    """Second change lands the next day, so neither can be isolated."""
    ctx = ctx_for(two_changes_one_campaign(tmp_path / "fx", 1), "acme")
    for e in ("acme-chg-0010", "acme-chg-0012"):
        assert suggested(ctx, e)["label"] == "cannot_be_determined", e


def test_two_changes_same_campaign_three_days_apart(tmp_path):
    """Three days apart gives clean days, so each change can be judged."""
    ctx = ctx_for(two_changes_one_campaign(tmp_path / "fx", 3), "acme")
    assert suggested(ctx, "acme-chg-0010")["label"] == "supported"
    assert suggested(ctx, "acme-chg-0012")["label"] == "ruled_out"
