"""Regression tests for bugs found and fixed in the cause analysis."""
import asyncio

import pytest
from fastapi.testclient import TestClient

import app.sandbox as sandbox_mod
import app.server as server
from app.agent import Agent
from app.config import get_settings
from app.data_access import ClientContext, DataStore
from app.sessions import SessionStore
from app.tools.base import ToolContext
from app.tools.registry import run_tool
from app.verifier import verify
from tests.scenarios import brand_only, tracking_only
from tests.test_agent import FakeLLM, answer_msg, call, collect, tools_msg

SEARCH = {"campaign_type": ["SEARCH"]}
FX = get_settings().fixtures_dir


def ctx_for(base, client):
    return ToolContext(DataStore(ClientContext.open(client, base)))


def label(ctx, event_id):
    return run_tool(ctx, "change_impact", {"change_event_id": event_id})["result"]["suggested_label"]["label"]


# Labels come from code

@pytest.mark.parametrize("client,event,expected", [
    ("acme", "acme-chg-0010", "supported"),  # Tuesday bidding change
    ("acme", "acme-chg-0011", "supported"),  # Brand budget cut, once wrongly ruled out
    ("acme", "acme-chg-0012", "ruled_out"),  # Friday negative keyword
    ("globex", "globex-chg-0008", "supported"),  # counting change is a measurement change
    ("globex", "globex-chg-0009", "supported"),  # pricing page is worse in GA4
])
def test_suggested_labels_on_the_sample_events(client, event, expected):
    assert label(ctx_for(FX, client), event) == expected


def test_labels_are_deterministic():
    ctx = ctx_for(FX, "acme")
    assert len({label(ctx, "acme-chg-0011") for _ in range(5)}) == 1


def test_brand_only_scenario(tmp_path):
    """With only the Brand budget cut left it is supported and carries most of the change."""
    base = brand_only(tmp_path / "fx")
    ctx = ctx_for(base, "acme")
    r = run_tool(ctx, "decompose_cpa_change", {"current_period": "last_week", "filters": SEARCH})["result"]
    seg = {x["segment"]: x["contribution"] for x in r["segments"]}
    assert r["change"]["total_change"] > 0
    assert seg["Search - Brand"] >= 0.8 * r["change"]["total_change"]
    assert label(ctx, "acme-chg-0011") == "supported"


def test_tracking_only_scenario(tmp_path):
    """With only the counting change left almost all of the rise is measurement."""
    base = tracking_only(tmp_path / "fx")
    ctx = ctx_for(base, "globex")
    x = run_tool(ctx, "crosscheck_ads_vs_ga4", {"current_period": "last_week",
                                                "ads_filters": SEARCH})["result"]
    split = x["measurement_vs_real"]
    assert abs(x["change_pct"]["ga4_key_events"]) < 1
    assert abs(split["real_effect"]) < 0.5
    assert split["measurement_effect"] >= 0.95 * split["cost_per_conversion"]["total_change"]
    assert label(ctx, "globex-chg-0008") == "supported"


# Measurement versus real

def test_globex_measurement_split():
    x = run_tool(ctx_for(FX, "globex"), "crosscheck_ads_vs_ga4",
                 {"current_period": "last_week", "ads_filters": SEARCH})["result"]["measurement_vs_real"]
    assert (x["expected_ads_conversions"], x["measurement_effect"], x["real_effect"]) == (175.37, 6.43, 10.47)
    assert "noise_only" not in x


def test_acme_measurement_split_is_marked_noise():
    x = run_tool(ctx_for(FX, "acme"), "crosscheck_ads_vs_ga4",
                 {"current_period": "last_week"})["result"]["measurement_vs_real"]
    assert x["noise_only"] is True


# Changes from unrounded values

def test_percent_changes_come_from_unrounded_values():
    """Desktop CPC change is computed from raw rows, not rounded ones."""
    r = run_tool(ctx_for(FX, "acme"), "compare_periods",
                 {"dataset": "ads_campaign_daily", "current_period": "last_week",
                  "group_by": ["device"]})["result"]
    desktop = next(g for g in r["groups"] if g["device"] == "DESKTOP")["metrics"]["cpc"]
    assert desktop["change_pct"] == 11.5
    search = run_tool(ctx_for(FX, "acme"), "compare_periods",
                      {"dataset": "ads_campaign_daily", "current_period": "last_week",
                       "filters": SEARCH})["result"]["total"]["cpc"]
    assert search["change_pct"] == 16.9


# Claim checks

@pytest.fixture(scope="module")
def acme_attributed():
    ctx = ctx_for(FX, "acme")
    d = run_tool(ctx, "decompose_cpa_change", {"current_period": "last_week", "filters": SEARCH})
    ids = {(c["segment"], c["effect"]): c["id"] for c in d["result"]["components"]}
    for e in ("acme-chg-0010", "acme-chg-0011"):
        run_tool(ctx, "change_impact", {"change_event_id": e})
    a = run_tool(ctx, "attribute_change", {"decomposition_evidence_id": d["evidence_id"], "causes": [
        {"label": "Generic bidding", "status": "supported", "change_event_id": "acme-chg-0010",
         "component_ids": [ids[("Search - Generic", "spend")], ids[("Search - Generic", "conversions")]]},
        {"label": "Brand budget cut", "status": "supported", "change_event_id": "acme-chg-0011",
         "component_ids": [ids[("Search - Brand", "spend")], ids[("Search - Brand", "conversions")]]}]})
    return ctx, a["result"]["table_markdown"]


@pytest.mark.parametrize("text,ok", [
    ("**Causes**\n\n{table}", True),
    ("The Brand campaign was unaffected [E1].", False),
    ("**Causes**\n\n| Cause | Status | Contribution | Evidence |\n|---|---|---|---|\n"
     "| Brand budget cut | Ruled out | 0.00 | E1 |", False),
    ("A small part of the change, 0.09, is unexplained [E1].", False),
    ("Nothing is unexplained here [E1].", True),
    ("CPA rose to 17.79 [E1].\n\n**Public context (web)**\nStatus trackers confirm no outage.", False),
    ("CPA rose to 17.79 [E1].\n\n**Public context (web)**\nWe found no reported outage.", True),
])
def test_claim_checks(acme_attributed, text, ok):
    ctx, table = acme_attributed
    r = verify(text.replace("{table}", table), ctx.evidence, ctx.profile)
    assert r.ok is ok, [i.message for i in r.errors]


# Sandbox and row ids

def test_run_python_fails_closed_without_os_sandbox(monkeypatch):
    monkeypatch.setattr(sandbox_mod, "_os_sandbox", lambda root: ([], ""))
    monkeypatch.delenv("SANDBOX_ALLOW_WITHOUT_OS_ISOLATION", raising=False)
    r = run_tool(ctx_for(FX, "acme"), "run_python", {"code": "emit(1)"})
    assert r["error_type"] == "invalid_request" and "disabled" in r["error"]


def test_every_row_id_is_reachable(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "s.db")
    monkeypatch.setattr(server, "store", store)
    monkeypatch.setattr(server, "_agent", Agent(store, FakeLLM([
        tools_msg(call("decompose_cpa_change", {"current_period": "last_week", "filters": SEARCH})),
        answer_msg("Search cost per conversion rose from 12.94 to 17.79 [E1].")])))
    monkeypatch.setattr(server, "_runtimes", {})
    c = TestClient(server.app)
    c.post("/chat", json={"client_id": "acme", "session_id": "ids-1", "message": "What happened?"})
    shown = store.get("ids-1").turns[0].shown
    assert "not a contiguous range" in shown and "GET /sessions/ids-1/evidence/E1" in shown
    ev = c.get("/sessions/ids-1/evidence/E1", params={"client_id": "acme"}).json()
    assert len(ev["sources"]["ads_campaign_daily"]) == 84
    assert c.get("/sessions/ids-1/evidence/E1", params={"client_id": "globex"}).status_code == 403
