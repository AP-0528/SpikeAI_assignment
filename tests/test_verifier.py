"""Verifier tests, including real saved answers that must pass or fail."""
import asyncio
import json
from pathlib import Path

import pytest

from app.agent import Agent
from app.config import get_settings
from app.data_access import ClientContext, DataStore
from app.evidence import EvidenceStore
from app.profile import build_profile
from app.sessions import Session, SessionStore
from app.tools.base import ToolContext
from app.tools.registry import run_tool
from app.verifier import verify
from tests.test_agent import FakeLLM, answer_msg, call, collect, tools_msg

DATA = Path(__file__).parent / "data"


@pytest.fixture(scope="module")
def profile():
    return build_profile(DataStore(ClientContext.open("acme", get_settings().fixtures_dir)))


def load(name):
    return Session.from_json((DATA / name).read_text())


def errors(result):
    return [i.message for i in result.errors]


# Real answers

def test_real_haiku_answer_is_caught(profile):
    s = load("haiku_acme_answer_session.json")
    r = verify(s.turns[0].answer, s.evidence, profile)
    assert not r.ok
    msgs = " ".join(errors(r))
    assert "Approximation 'about 3" in msgs  # approximate figure
    assert "37% does not match any tool result" in msgs  # the true figure differs


def test_real_sonnet_answer_figures_all_match(profile):
    """Every figure in the real Sonnet answers matches, only the unexplained wording is flagged."""
    s = load("sonnet_acme_answer_session.json")
    for t in s.turns:
        r = verify(t.answer, s.evidence, profile)
        assert r.figures_checked == r.figures_matched > 10
        assert all(i.kind == "claim" and "unexplained" in i.message.lower() for i in r.errors), errors(r)


@pytest.mark.parametrize("original,tampered,expected", [
    ("17.79", "17.97", "17.97 does not match"),  # swapped digits
    ("37.5%", "38%", "38% does not match"),  # model rounding
    ("86.2%", "86.5%", "86.5% does not match"),  # made up share
])
def test_injected_wrong_figure_is_caught(profile, original, tampered, expected):
    s = load("sonnet_acme_answer_session.json")
    answer = s.turns[0].answer
    assert original in answer
    r = verify(answer.replace(original, tampered, 1), s.evidence, profile)
    assert not r.ok and any(expected in m for m in errors(r)), errors(r)


# Unit cases

@pytest.fixture
def ev():
    store = EvidenceStore()
    store.add("decompose_cpa_change", {"current": {"start": "2026-11-30"}}, "q", {},
              {"cpa": {"previous": 12.94, "current": 17.79, "change_pct": 37.5},
               "cost": 10102.24, "event": "acme-chg-0010", "name": "Generic RSA #3",
               "old": "TARGET_CPA (target 30.00)", "kw": "top 10 boots"})
    store.add("ads_change_history", {}, "q", {}, {"count": 2, "change_pct": -19.3})
    store.add("web_search", {"query": "x"}, "q", {}, {"summary": "Outage on 23 Nov, 41 reports"},
              prefix="W")
    return store


@pytest.mark.parametrize("text", [
    "CPA rose from 12.94 to 17.79 (+37.5%) [E1].",
    "Cost was 10,102.24 [E1] and conversions fell 19.3% [E2].",
    "Change acme-chg-0010 on Generic RSA #3 moved the target from 30.00 [E1].",
    "The keyword top 10 boots, page /pricing-v2, ids c4 and E2 [E1] 12.94.",
    "On 1 Dec at 14:05 (2026-12-01) CPA rose to 17.79 [E1].",
    "| Generic bidding | Supported | 37.5% | E1 |",
    "Saved to `reports/acme/20261210-205303_s1_report.md` and reports/acme/20261210_x.md [E1] 12.94.",
    "Generic was 12.94 on 11-30 and 17.79 on 12-01 [E1].",
])
def test_clean_text_passes(ev, profile, text):
    r = verify(text, ev, profile)
    assert r.ok, errors(r)


@pytest.mark.parametrize("text,kind", [
    ("CPA rose about 37% [E1].", "approximation"),
    ("CPA roughly doubled [E1].", "approximation"),
    ("CPA rose to 18.00 [E1].", "figure"),
    ("CPA rose to 17.79 [E9].", "citation"),
    ("CPA rose to 17.79.", "citation"),
    ("CPA rose to 17.79 on 2026-12-09 [E1].", "date"),
    ("CPA rose to 17.79 on 15 Dec [E1].", "date"),
    ("CPA rose to 17.79 on 12-09 [E1].", "date"),
    ("Google had an outage with 41 reports [W1].", "web"),
])
def test_problems_are_errors(ev, profile, text, kind):
    r = verify(text, ev, profile)
    assert not r.ok and any(i.kind == kind for i in r.errors), [(i.kind, i.message) for i in r.issues]


def test_web_context_allowed_in_its_own_section(ev, profile):
    text = ("CPA rose to 17.79 [E1].\n\n**Public context (web)**\n"
            "Google Ads had an outage on 23 Nov with 41 reports [W1].")
    r = verify(text, ev, profile)
    assert r.ok, errors(r)


def test_client_figure_cited_to_web_is_not_accepted(ev, profile):
    text = "**Public context (web)**\nCPA was 17.79 [W1]."
    r = verify(text, ev, profile)
    assert not r.ok  # a client figure cannot be backed by web evidence


def test_figure_under_wrong_citation_is_a_warning(ev, profile):
    r = verify("Conversions fell 19.3% [E1].", ev, profile)
    assert r.ok and any(i.kind == "figure" for i in r.warnings)


# Inside the agent

def test_agent_repairs_a_wrong_figure_before_showing_it(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    s = store.open("v1", "acme", {})[0]
    llm = FakeLLM([
        tools_msg(call("decompose_cpa_change", {"current_period": "last_week",
                                                "filters": {"campaign_type": ["SEARCH"]}})),
        answer_msg("Search CPA rose from 12.94 to 19.99 [E1]."),  # wrong figure
        answer_msg("Search CPA rose from 12.94 to 17.79 [E1]."),  # fixed
    ])
    turn, events = asyncio.run(collect(Agent(store, llm), s, "What happened?"))
    v = [d for e, d in events if e == "verification"]
    assert [x["ok"] for x in v] == [False, True]
    assert "19.99 does not match" in v[0]["errors"][0]
    assert "VERIFICATION FAILED" in llm.seen[2]["messages"][-1]["content"]
    assert "19.99" not in turn.shown and "✅ **Verified:**" in turn.shown
    assert turn.verification["repairs"] == 1


def test_agent_flags_figures_it_could_not_repair(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    s = store.open("v2", "acme", {})[0]
    bad = answer_msg("Search CPA rose about 40% [E1].")
    llm = FakeLLM([tools_msg(call("decompose_cpa_change", {"current_period": "last_week"})),
                   bad, bad, bad])
    turn, _ = asyncio.run(collect(Agent(store, llm), s, "What happened?"))
    assert "⚠️ **Not fully verified:**" in turn.shown
    assert turn.verification["repairs"] == 2 and not turn.verification["final"]["ok"]


# Report draft

@pytest.fixture
def report_ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORTS_DIR", str(tmp_path / "reports"))
    ctx = ToolContext(DataStore(ClientContext.open("acme", get_settings().fixtures_dir)),
                      session_id="rep-1")
    run_tool(ctx, "decompose_cpa_change", {"current_period": "last_week",
                                           "filters": {"campaign_type": ["SEARCH"]}})
    return ctx, tmp_path / "reports"


def test_report_draft_is_saved_with_sources_and_checklist(report_ctx):
    ctx, root = report_ctx
    r = run_tool(ctx, "save_report_draft", {
        "title": "Weekly client report",
        "summary_markdown": "Search cost per conversion rose from 12.94 to 17.79 [E1]."})
    assert "error" not in r, r
    files = list((root / "acme").glob("*.md"))
    assert len(files) == 1 and r["result"]["saved_to"].endswith(files[0].name)
    text = files[0].read_text()
    for part in ("DRAFT", "Sources (client data)", "Reviewer checklist", "acme-adscamp-",
                 "✅ 2 figures checked", "123-456-7890"):
        assert part in text, part
    assert len(ctx.evidence.all()) == 1  # saving a report is not evidence


def test_report_draft_with_wrong_figure_is_refused(report_ctx):
    ctx, root = report_ctx
    r = run_tool(ctx, "save_report_draft", {"title": "x",
                                            "summary_markdown": "CPA rose to 18.50 [E1]."})
    assert r["error_type"] == "invalid_request" and "NOT saved" in r["error"]
    assert not (root / "acme").exists() or not list((root / "acme").glob("*.md"))


def test_report_draft_refuses_other_client(report_ctx):
    ctx, _ = report_ctx
    r = run_tool(ctx, "save_report_draft", {"title": "x", "summary_markdown": "y",
                                            "client_id": "globex"})
    assert r["error_type"] == "permission_denied"


# Web search

class WebLLM(FakeLLM):
    """Fake model whose web search call returns citations."""

    async def chat(self, messages, tools=None, tool_choice=None, max_tokens=0, on_status=None,
                   extra_body=None, model=None):
        if extra_body and "web_search_options" in extra_body:
            from app.llm import LLMResponse
            self.web_queries = getattr(self, "web_queries", []) + [messages[-1]["content"]]
            return LLMResponse({"role": "assistant", "content": "No Google Ads outage was "
                                "reported between 30 Nov and 6 Dec."}, "stop", 0.01, None, 1, 1,
                               "web", citations=[[{"url": "https://status.example/ads",
                                                   "title": "Status", "cited_text": "No incidents"}]])
        return await super().chat(messages, tools, tool_choice, max_tokens, on_status)


@pytest.mark.parametrize("query", ["Acme Outdoor Co competitor sale", "acme ads outage",
                                   "account 123-456-7890 issue", "why CPA 17.79"])
def test_web_queries_with_client_data_are_refused(tmp_path, query):
    store = SessionStore(tmp_path / "s.db")
    llm = WebLLM([tools_msg(call("web_search", {"query": query})), answer_msg("ok")])
    turn, events = asyncio.run(collect(Agent(store, llm), store.open("w0", "acme", {})[0], "q"))
    res = [d for e, d in events if e == "tool_result"][0]
    assert "Refused" in res["error"] and not getattr(llm, "web_queries", [])


def test_web_results_are_w_evidence_in_a_separate_section(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    llm = WebLLM([
        tools_msg(call("decompose_cpa_change", {"current_period": "last_week",
                                                "filters": {"campaign_type": ["SEARCH"]}}),
                  call("web_search", {"query": "Google Ads outage December 2026"})),
        answer_msg("Search CPA rose from 12.94 to 17.79 [E1].\n\n**Public context (web)**\n"
                   "No outage was reported [W1]."),
    ])
    turn, _ = asyncio.run(collect(Agent(store, llm), store.open("w1", "acme", {})[0], "q"))
    assert turn.evidence_ids == ["E1", "W1"]
    assert "Public web sources" in turn.shown and "https://status.example/ads" in turn.shown
    assert "✅ **Verified:**" in turn.shown
