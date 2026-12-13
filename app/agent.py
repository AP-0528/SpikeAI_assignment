"""Agent loop that turns one user message into tool calls and a verified, sourced answer."""
from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Awaitable, Callable

from .config import get_settings
from .data_access import ClientContext, DataStore
from .llm import LLMClient, LLMError
from .prompts import system_prompt
from .sessions import Session, SessionStore, Turn
from .tools.base import ToolContext
from .sources import build_sources, cited_ids  # noqa: F401 (re-exported)
from .tools.registry import run_tool_async, tool_schemas
from .verifier import footer, verify

MAX_STEPS = int(os.getenv("AGENT_MAX_STEPS", "14"))
MAX_TURN_COST_USD = float(os.getenv("MAX_TURN_COST_USD", "1.00"))
MAX_TOOL_CALLS_PER_STEP = 8
SAFETY_STOP_TEXT = ("The model declined this request: its safety filter stopped the reply. Nothing "
                    "was run for it. In this conversation I can only work with this client's data.")
MAX_REPAIRS = int(os.getenv("VERIFY_MAX_REPAIRS", "2"))
# Output token limit per call, raised once if a reply gets cut off since thinking models use part of it.
MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "4000"))
MAX_TOKENS_RETRY = int(os.getenv("LLM_MAX_TOKENS_RETRY", "16000"))
EMPTY_REPLY_NUDGE = {"role": "user", "content": "(Continue: call the tools you still need, or "
                                                "write the final answer now.)"}

Emit = Callable[[str, dict], Awaitable[None]]
def _history(session: Session, current: Turn) -> list[dict]:
    """Replay earlier turns briefly, full tool results stay in the evidence store."""
    msgs: list[dict] = []
    for t in session.turns:
        if t is current:
            break
        msgs.append({"role": "user", "content": t.user})
        if t.answer:
            msgs.append({"role": "assistant", "content": t.answer})
        else:
            got = ", ".join(t.evidence_ids) or "none"
            msgs.append({"role": "assistant",
                         "content": f"[This request was {t.status} before an answer. Evidence "
                                    f"gathered: {got}.]"})
    msgs.append({"role": "user", "content": current.user})
    return msgs + current.messages


def _summarise(result: dict) -> dict:
    """Short version of a tool result for the progress stream."""
    if "error" in result:
        return {"error": result["error"][:300], "error_type": result.get("error_type")}
    out = {"evidence_id": result.get("evidence_id"), "query": result.get("query", "")[:300]}
    r = result.get("result") or {}
    for key in ("change", "change_pct", "flags", "count", "confounded", "total", "saved_to"):
        if key in r:
            out[key] = r[key]
    return out


def _close_dangling_tool_calls(turn: Turn) -> None:
    """After a cancel every tool call needs a result or the next call fails."""
    answered = {m.get("tool_call_id") for m in turn.messages if m.get("role") == "tool"}
    for m in list(turn.messages):
        for tc in m.get("tool_calls") or []:
            if tc["id"] not in answered:
                turn.messages.append({"role": "tool", "tool_call_id": tc["id"],
                                      "content": json.dumps({"error": "Cancelled: the user sent "
                                                                      "a new message."})})


class Agent:
    def __init__(self, store: SessionStore, llm: LLMClient | None = None):
        self.store = store
        self.llm = llm or LLMClient()
        self.fixtures_dir = get_settings().fixtures_dir

    async def run_turn(self, session: Session, user_message: str, emit: Emit,
                       model: str | None = None) -> Turn:
        """Answer one message, optionally on a different model for this turn."""
        turn = Turn(id=len(session.turns) + 1, user=user_message, model=model or self.llm.model)
        pick = {"model": model} if model else {}
        session.turns.append(turn)
        self.store.save(session)
        ctx = ToolContext(DataStore(ClientContext.open(session.client_id, self.fixtures_dir)),
                          evidence=session.evidence, session_id=session.session_id,
                          llm=self.llm)
        tools = tool_schemas()

        async def status(text: str) -> None:
            await emit("status", {"message": text})

        def system() -> dict:
            return {"role": "system",
                    "content": system_prompt(ctx.profile, session.evidence, MAX_STEPS)}

        try:
            await emit("turn_started", {"turn": turn.id, "model": turn.model})
            empty_replies = repairs = 0
            max_tokens = MAX_TOKENS
            attempts: list[dict] = []
            for step in range(1, MAX_STEPS + 1):
                if turn.cost_usd >= MAX_TURN_COST_USD:
                    await status(f"Cost cap for one question reached "
                                 f"(${MAX_TURN_COST_USD:.2f}); answering with what I have.")
                    break
                await emit("step", {"step": step, "max_steps": MAX_STEPS})
                extra = [EMPTY_REPLY_NUDGE] if empty_replies else []
                resp = await self.llm.chat([system()] + _history(session, turn) + extra,
                                           tools=tools, max_tokens=max_tokens, on_status=status,
                                           **pick)
                self._account(session, turn, resp)
                msg = resp.message
                if resp.finish_reason == "length" and max_tokens < MAX_TOKENS_RETRY:
                    # Reply was cut off at the limit, skip it and ask again once with more room.
                    max_tokens = MAX_TOKENS_RETRY
                    await status("The reply was cut off at the length limit; asking again "
                                 "with more room.")
                    continue
                if not msg.get("tool_calls") and not (msg.get("content") or "").strip():
                    # Model sometimes ends with an empty reply, nudge it to continue a couple of times.
                    empty_replies += 1
                    await status(f"Model returned an empty reply ({resp.finish_reason}); "
                                 f"asking it to continue ({empty_replies}/2).")
                    if empty_replies > 2:
                        break
                    continue
                calls = (msg.get("tool_calls") or [])[:MAX_TOOL_CALLS_PER_STEP]
                if calls:
                    msg["tool_calls"] = calls
                turn.messages.append(msg)
                self.store.save(session)
                if not calls and resp.finish_reason in ("content_filter", "refusal"):
                    # Safety filter stopped the reply, never show the fragment.
                    await status("The model stopped this reply with a safety filter.")
                    turn.messages[-1] = {"role": "assistant", "content": SAFETY_STOP_TEXT}
                    return await self._finish(session, turn, SAFETY_STOP_TEXT, emit, None, attempts)
                if not calls:
                    # Draft answer, verify every figure before the user sees it.
                    draft = msg.get("content") or ""
                    if resp.finish_reason == "length":
                        draft += "\n\n*(This answer was cut off at the length limit.)*"
                    result = verify(draft, session.evidence, ctx.profile)
                    attempts.append(result.to_dict())
                    await emit("verification", {"attempt": len(attempts), "ok": result.ok,
                                                "figures_checked": result.figures_checked,
                                                "errors": [i.message for i in result.errors]})
                    if not result.ok and repairs < MAX_REPAIRS:
                        repairs += 1
                        await status(f"Verifier found {len(result.errors)} problem(s); asking "
                                     f"the model to fix them (repair {repairs}/{MAX_REPAIRS}).")
                        turn.messages.append({"role": "user", "content": result.feedback()})
                        self.store.save(session)
                        continue
                    return await self._finish(session, turn, draft, emit, result, attempts)
                if msg.get("content"):
                    await emit("thinking", {"text": msg["content"]})
                for tc in calls:
                    await self._run_call(ctx, session, turn, tc, emit)
            # Step or cost limit reached, write the answer from the evidence so far.
            await status("Step limit reached; writing the answer from the evidence so far.")
            nudge = {"role": "user", "content": "Stop investigating now. Write the answer from "
                     "the evidence already gathered, and say clearly what you could not check."}
            resp = await self.llm.chat([system()] + _history(session, turn) + [nudge],
                                       tools=tools, tool_choice="none", max_tokens=max_tokens,
                                       on_status=status, **pick)
            self._account(session, turn, resp)
            draft = resp.message.get("content") or ""
            result = verify(draft, session.evidence, ctx.profile)
            attempts.append(result.to_dict())
            return await self._finish(session, turn, draft, emit, result, attempts)
        except asyncio.CancelledError:
            turn.status = "interrupted"
            _close_dangling_tool_calls(turn)
            self.store.save(session)
            await emit("interrupted", {"turn": turn.id, "evidence_ids": turn.evidence_ids})
            raise
        except LLMError as e:
            turn.status, turn.error = "error", str(e)
            _close_dangling_tool_calls(turn)
            self.store.save(session)
            await emit("error", {"message": str(e), "evidence_ids": turn.evidence_ids})
            return turn

    def _account(self, session: Session, turn: Turn, resp) -> None:
        turn.cost_usd += resp.cost_usd
        turn.llm_calls += 1
        session.cost_usd += resp.cost_usd
        self.last_key_spend = resp.key_spend_usd

    async def _run_call(self, ctx: ToolContext, session: Session, turn: Turn, tc: dict,
                        emit: Emit) -> None:
        name = tc["function"]["name"]
        try:
            args = json.loads(tc["function"].get("arguments") or "{}")
            if not isinstance(args, dict):
                raise ValueError("arguments must be a JSON object")
        except (json.JSONDecodeError, ValueError) as e:
            result = {"error": f"Arguments were not valid JSON: {e}",
                      "error_type": "invalid_request"}
            args = {}
        else:
            await emit("tool_call", {"id": tc["id"], "name": name, "arguments": args})
            result = await run_tool_async(ctx, name, args)
        if result.get("evidence_id") and "note" not in result:
            turn.evidence_ids.append(result["evidence_id"])
        await emit("tool_result", {"id": tc["id"], "name": name, **_summarise(result)})
        turn.messages.append({"role": "tool", "tool_call_id": tc["id"],
                              "content": json.dumps(result, separators=(",", ":"), default=str)})
        self.store.save(session)

    async def _finish(self, session: Session, turn: Turn, answer: str, emit: Emit,
                      result=None, attempts: list[dict] | None = None) -> Turn:
        answer = answer.strip() or "I could not produce an answer."
        sources, cited = build_sources(session.evidence, answer, session_id=session.session_id)
        note = footer(result) if result else ""
        turn.verification = {"attempts": attempts or [], "repairs": max(0, len(attempts or []) - 1),
                             "final": result.to_dict() if result else None}
        turn.answer, turn.shown, turn.status = answer, answer + note + sources, "done"
        self.store.save(session)
        for chunk in re.split(r"(?<=\n)", turn.shown):
            if chunk:
                await emit("answer_delta", {"text": chunk})
        await emit("answer_done", {"turn": turn.id, "cited_evidence": cited,
                                   "verified": bool(result and result.ok),
                                   "cost_usd": round(turn.cost_usd, 4),
                                   "llm_calls": turn.llm_calls,
                                   "session_cost_usd": round(session.cost_usd, 4),
                                   "key_spend_usd": getattr(self, "last_key_spend", None)})
        return turn
