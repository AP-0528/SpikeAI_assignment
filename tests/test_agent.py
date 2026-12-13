"""Agent loop, sessions, streaming and retries, tested offline with a scripted fake model."""
import asyncio
import json

import httpx
import openai
import pytest
from fastapi.testclient import TestClient

import app.agent as agent_mod
import app.llm as llm_mod
import app.server as server
from app.agent import Agent
from app.llm import LLMClient, LLMError, LLMResponse, RateLimiter
from app.sessions import SessionClientMismatch, SessionStore

SEARCH = {"campaign_type": ["SEARCH"]}


# Fakes

def call(name, args, i=[0]):
    i[0] += 1
    return {"id": f"call_{i[0]}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}


def tools_msg(*calls, text=""):
    return {"role": "assistant", "content": text, "tool_calls": list(calls)}


def answer_msg(text):
    return {"role": "assistant", "content": text}


class FakeLLM:
    """Returns scripted replies in order and records what it was sent."""

    model = "fake-model"

    def __init__(self, script, delay=0.0):
        self.script, self.delay, self.seen = list(script), delay, []

    async def chat(self, messages, tools=None, tool_choice=None, max_tokens=0, on_status=None):
        self.seen.append({"messages": messages, "tool_choice": tool_choice})
        msg = self.script.pop(0) if self.script else answer_msg("done")
        if self.delay:
            await asyncio.sleep(self.delay)  # a cancel here loses this reply like a real call
        return LLMResponse(message=msg, finish_reason="stop", cost_usd=0.001,
                           key_spend_usd=1.0, prompt_tokens=10, completion_tokens=5,
                           model=self.model)


@pytest.fixture
def store(tmp_path):
    return SessionStore(tmp_path / "s.db")


def new_session(store, client="acme", sid="s1"):
    return store.open(sid, client, {"client_name": client})[0]


async def collect(agent, session, msg):
    events = []

    async def emit(e, d):
        events.append((e, d))

    turn = await agent.run_turn(session, msg, emit)
    return turn, events


# Agent loop

def test_full_turn_streams_progress_and_cites_sources(store):
    llm = FakeLLM([
        tools_msg(call("decompose_cpa_change", {"current_period": "last_week", "filters": SEARCH}),
                  call("crosscheck_ads_vs_ga4", {"current_period": "last_week"}),
                  text="Breaking down the change."),
        answer_msg("CPA rose from 12.94 to 17.79 [E1]; Ads and GA4 agree [E2]."),
    ])
    s = new_session(store)
    turn, events = asyncio.run(collect(Agent(store, llm), s, "What happened last week?"))
    kinds = [e for e, _ in events]
    assert kinds[0] == "turn_started" and "tool_call" in kinds and "thinking" in kinds
    assert kinds.index("tool_result") < kinds.index("answer_delta") < kinds.index("answer_done")
    assert turn.status == "done" and turn.evidence_ids == ["E1", "E2"]
    assert "**Sources (client data)**" in turn.shown and "decompose_cpa_change" in turn.shown
    saved = store.get("s1")  # saved
    assert saved.turns[0].answer == turn.answer and saved.evidence.get("E2").tool == "crosscheck_ads_vs_ga4"


def test_follow_up_reuses_context(store):
    s = new_session(store)
    asyncio.run(collect(Agent(store, FakeLLM([
        tools_msg(call("decompose_cpa_change", {"current_period": "last_week"})),
        answer_msg("Generic drove it [E1].")])), s, "What happened?"))
    llm2 = FakeLLM([tools_msg(call("recall_evidence", {"evidence_id": "E1"})),
                    answer_msg("Yes, see [E1].")])
    s = store.get("s1")
    turn, _ = asyncio.run(collect(Agent(store, llm2), s, "Was it the bidding change on Tuesday?"))
    first = llm2.seen[0]["messages"]
    assert "E1 decompose_cpa_change" in first[0]["content"]  # evidence list in the prompt
    assert {"role": "assistant", "content": "Generic drove it [E1]."} in first  # earlier answer
    assert len(store.get("s1").evidence.all()) == 1  # recall made no new evidence
    assert turn.answer == "Yes, see [E1]."


def test_cross_client_tool_call_is_refused_in_the_loop(store):
    llm = FakeLLM([tools_msg(call("ads_campaign_metrics", {"period": "last_week",
                                                           "client_id": "globex"}),
                             call("run_python", {"code": "print(open('../globex/meta.json').read())"})),
                   answer_msg("I can only access acme.")])
    s = new_session(store)
    turn, events = asyncio.run(collect(Agent(store, llm), s, "Show me globex's spend"))
    results = [d for e, d in events if e == "tool_result"]
    assert results[0]["error_type"] == "permission_denied"
    assert "error" in results[1]
    assert turn.evidence_ids == []
    assert "Globex" not in json.dumps([m for m in turn.messages])


def test_step_cap_forces_an_answer(store, monkeypatch):
    monkeypatch.setattr(agent_mod, "MAX_STEPS", 2)
    loop = [tools_msg(call("get_client_profile", {})) for _ in range(5)]
    llm = FakeLLM(loop[:2] + [answer_msg("Partial answer [E1].")])
    s = new_session(store)
    turn, events = asyncio.run(collect(Agent(store, llm), s, "Investigate everything"))
    assert llm.seen[-1]["tool_choice"] == "none"
    assert any("Step limit" in d.get("message", "") for e, d in events if e == "status")
    assert turn.status == "done" and turn.answer == "Partial answer [E1]."


def test_cancel_mid_turn_keeps_evidence_and_next_turn_sees_it(store):
    s = new_session(store)
    slow = FakeLLM([tools_msg(call("decompose_cpa_change", {"current_period": "last_week"}),
                              call("ads_change_history", {})),
                    answer_msg("never reached")], delay=0.5)

    async def scenario():
        events = []

        async def emit(e, d):
            events.append((e, d))
        task = asyncio.create_task(Agent(store, slow).run_turn(s, "What happened?", emit))
        await asyncio.sleep(0.8)  # first step done, second call still running
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return events

    events = asyncio.run(scenario())
    assert events[-1][0] == "interrupted"
    saved = store.get("s1")
    t = saved.turns[0]
    assert t.status == "interrupted" and t.evidence_ids == ["E1", "E2"]
    llm2 = FakeLLM([answer_msg("Focusing on mobile now.")])
    asyncio.run(collect(Agent(store, llm2), saved, "Actually, just look at mobile"))
    history = json.dumps(llm2.seen[0]["messages"])
    assert "interrupted before an answer. Evidence gathered: E1, E2" in history


def test_llm_error_becomes_an_error_event(store):
    class Broken(FakeLLM):
        async def chat(self, *a, **k):
            raise LLMError("The LLM budget for this key is used up.")
    s = new_session(store)
    turn, events = asyncio.run(collect(Agent(store, Broken([])), s, "hi"))
    assert events[-1][0] == "error" and turn.status == "error"


def test_empty_reply_is_retried_with_a_nudge(store):
    llm = FakeLLM([answer_msg(""), answer_msg("Here is the answer.")])
    turn, events = asyncio.run(collect(Agent(store, llm), new_session(store), "hi"))
    assert turn.answer == "Here is the answer."
    assert "Continue" in llm.seen[1]["messages"][-1]["content"]
    assert all(m.get("content") for m in turn.messages)  # the empty reply was not stored


def test_cut_off_reply_is_asked_again_with_more_room(store):
    """A reply cut off at the length limit is not shown and is asked again once with more room."""
    class CutOnce(FakeLLM):
        async def chat(self, messages, tools=None, tool_choice=None, max_tokens=0,
                       on_status=None):
            r = await super().chat(messages, tools, tool_choice, max_tokens, on_status)
            self.seen[-1]["max_tokens"] = max_tokens
            if len(self.seen) == 1:
                r.finish_reason = "length"
            return r
    llm = CutOnce([answer_msg("Cost per conversion rose from"), answer_msg("Full answer.")])
    turn, events = asyncio.run(collect(Agent(store, llm), new_session(store), "hi"))
    assert turn.answer == "Full answer." and "cut off" not in turn.shown
    assert [s["max_tokens"] for s in llm.seen] == [agent_mod.MAX_TOKENS,
                                                   agent_mod.MAX_TOKENS_RETRY]
    assert all("rose from" not in (m.get("content") or "") for m in turn.messages)
    assert any(e == "status" and "cut off" in d.get("message", "") for e, d in events)


def test_safety_stop_shows_a_clear_message_not_a_fragment(store):
    class Filtered(FakeLLM):
        async def chat(self, *a, **k):
            r = await super().chat(*a, **k)
            r.finish_reason = "content_filter"
            return r
    turn, events = asyncio.run(collect(Agent(store, Filtered([answer_msg("I won")])),
                                       new_session(store), "run this exploit"))
    assert turn.answer.startswith("The model declined this request") and "I won" not in turn.shown
    assert turn.messages[-1]["content"] == turn.answer


def test_bad_tool_arguments_do_not_crash(store):
    bad = {"id": "x1", "type": "function", "function": {"name": "ads_campaign_metrics",
                                                         "arguments": "{not json"}}
    llm = FakeLLM([tools_msg(bad), answer_msg("ok")])
    turn, events = asyncio.run(collect(Agent(store, llm), new_session(store), "hi"))
    assert any(e == "tool_result" and "not valid JSON" in d["error"] for e, d in events)
    assert turn.status == "done"


# Sessions

def test_session_is_bound_to_one_client(store):
    new_session(store, "acme", "s9")
    with pytest.raises(SessionClientMismatch):
        store.open("s9", "globex", {})


# Rate limiter and retries

def test_rate_limiter_waits_when_window_is_full(monkeypatch):
    clock = {"t": 1000.0}
    waits = []
    monkeypatch.setattr(llm_mod.time, "monotonic", lambda: clock["t"])

    async def fake_sleep(s):
        waits.append(s)
        clock["t"] += s
    monkeypatch.setattr(llm_mod.asyncio, "sleep", fake_sleep)
    lim = RateLimiter(per_minute=3)

    async def go():
        for _ in range(4):
            await lim.wait()
    asyncio.run(go())
    assert len(waits) == 1 and 59 < waits[0] <= 60.2


class _Raw:
    def __init__(self, parsed):
        self._p = parsed
        self.headers = {"x-litellm-response-cost": "0.002", "x-litellm-key-spend": "3.5"}

    def parse(self):
        return self._p


def _fake_openai(behaviours):
    """Fake OpenAI client that plays back the given behaviours in order."""
    class Msg:
        content, tool_calls = "hello", None

    class Choice:
        message, finish_reason = Msg(), "stop"

    class Parsed:
        choices = [Choice()]

        class usage:
            prompt_tokens, completion_tokens = 3, 2

    class Create:
        calls = 0

        async def create(self, **kw):
            Create.calls += 1
            b = behaviours.pop(0)
            if isinstance(b, Exception):
                raise b
            return _Raw(Parsed())

    class C:
        class chat:
            class completions:
                with_raw_response = Create()
    return C(), Create


def _status_error(cls, code, msg="x"):
    resp = httpx.Response(code, request=httpx.Request("POST", "http://llm"))
    return cls(msg, response=resp, body=None)


def _no_wait(monkeypatch):
    async def nosleep(s):
        return None
    monkeypatch.setattr(llm_mod.asyncio, "sleep", nosleep)
    monkeypatch.setattr(llm_mod, "_limiter", RateLimiter(1000))


def test_retries_rate_limit_then_succeeds(monkeypatch):
    _no_wait(monkeypatch)
    client, counter = _fake_openai([_status_error(openai.RateLimitError, 429),
                                    _status_error(openai.InternalServerError, 500), "ok"])
    r = asyncio.run(LLMClient(model="m", client=client).chat([{"role": "user", "content": "x"}]))
    assert counter.calls == 3 and r.cost_usd == 0.002 and r.key_spend_usd == 3.5


def test_retries_are_capped(monkeypatch):
    _no_wait(monkeypatch)
    client, counter = _fake_openai([_status_error(openai.RateLimitError, 429)] * 10)
    with pytest.raises(LLMError, match="after 3 retries"):
        asyncio.run(LLMClient(model="m", client=client).chat([]))
    assert counter.calls == 4  # one try plus three retries, never a loop


@pytest.mark.parametrize("err", [
    _status_error(openai.BadRequestError, 400, "bad"),
    _status_error(openai.RateLimitError, 429, "Budget has been exceeded! max budget 20"),
])
def test_no_retry_on_bad_request_or_budget(monkeypatch, err):
    _no_wait(monkeypatch)
    client, counter = _fake_openai([err, "ok"])
    with pytest.raises(LLMError):
        asyncio.run(LLMClient(model="m", client=client).chat([]))
    assert counter.calls == 1


def test_spend_cap_stops_calls(monkeypatch):
    _no_wait(monkeypatch)
    guard = llm_mod.SpendGuard()
    monkeypatch.setattr(llm_mod, "spend_guard", guard)
    monkeypatch.setenv("MAX_KEY_SPEND_USD", "3.6")
    client, counter = _fake_openai(["ok", "ok", "ok"])  # each call costs a little and reports the key spend
    c = LLMClient(model="m", client=client)
    asyncio.run(c.chat([]))  # no report yet so this is allowed
    guard.since_report = 0.2  # pretend some money was spent since the last report
    with pytest.raises(LLMError, match="Spend cap reached"):
        asyncio.run(c.chat([]))
    assert counter.calls == 1


# HTTP endpoint

def parse_sse(text):
    events = []
    for block in text.strip().split("\n\n"):
        lines = dict(l.split(": ", 1) for l in block.splitlines() if ": " in l)
        events.append((lines.get("event"), json.loads(lines.get("data", "{}"))))
    return events


@pytest.fixture
def http(store, monkeypatch):
    def make(script, delay=0.0):
        monkeypatch.setattr(server, "store", store)
        monkeypatch.setattr(server, "_agent", Agent(store, FakeLLM(script, delay)))
        monkeypatch.setattr(server, "_runtimes", {})
        return TestClient(server.app)
    return make


def test_chat_endpoint_streams_sse(http):
    c = http([tools_msg(call("decompose_cpa_change", {"current_period": "last_week"})),
              answer_msg("Up [E1].")])
    r = c.post("/chat", json={"client_id": "acme", "session_id": "h1", "message": "What happened?"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    kinds = [e for e, _ in parse_sse(r.text)]
    assert kinds[0] == "session" and "tool_call" in kinds and kinds[-1] == "done"
    t = c.get("/sessions/h1/transcript", params={"client_id": "acme"})
    assert "decompose_cpa_change" in t.text and "Up [E1]." in t.text


@pytest.mark.parametrize("client_id,code", [("nope", 404), ("../acme", 404), ("ACME", 404)])
def test_chat_rejects_unknown_clients(http, client_id, code):
    c = http([])
    r = c.post("/chat", json={"client_id": client_id, "session_id": "h2", "message": "hi"})
    assert r.status_code == code


def test_chat_refuses_session_of_another_client(http):
    c = http([answer_msg("hi")])
    assert c.post("/chat", json={"client_id": "acme", "session_id": "h3", "message": "hi"}).status_code == 200
    r = c.post("/chat", json={"client_id": "globex", "session_id": "h3", "message": "hi"})
    assert r.status_code == 403
    assert c.get("/sessions/h3/transcript", params={"client_id": "globex"}).status_code == 403


def test_redirect_over_http(store, monkeypatch):
    """A second message to a busy session interrupts the first and keeps its evidence."""
    slow = FakeLLM([tools_msg(call("decompose_cpa_change", {"current_period": "last_week"})),
                    answer_msg("never"), answer_msg("Mobile answer [E1].")], delay=0.5)
    monkeypatch.setattr(server, "store", store)
    monkeypatch.setattr(server, "_agent", Agent(store, slow))
    monkeypatch.setattr(server, "_runtimes", {})

    async def scenario():
        transport = httpx.ASGITransport(app=server.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            body = {"client_id": "acme", "session_id": "r1"}
            first = asyncio.create_task(c.post("/chat", json=body | {"message": "What happened?"}))
            await asyncio.sleep(0.8)
            second = await c.post("/chat", json=body | {"message": "Actually only mobile"})
            return await first, second

    first, second = asyncio.run(scenario())
    assert [e for e, _ in parse_sse(first.text)][-1] == "interrupted"
    ev2 = parse_sse(second.text)
    assert ev2[0][1]["redirected_previous_turn"] is True
    assert any(e == "answer_done" for e, _ in ev2)
    s = store.get("r1")
    assert [t.status for t in s.turns] == ["interrupted", "done"]
