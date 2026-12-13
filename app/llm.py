"""LLM client for the LiteLLM proxy with rate limiting, retries and cost tracking."""
from __future__ import annotations

import asyncio
import os
import random
import time
from collections import deque
from dataclasses import dataclass
from typing import Awaitable, Callable

import openai
from openai import AsyncOpenAI

from .config import get_settings

CALLS_PER_MINUTE = int(os.getenv("LLM_CALLS_PER_MINUTE", "9"))  # one below the key limit


class SpendGuard:
    """Optional cap on the key's total spend, calls stop once it is reached."""

    def __init__(self):
        self.reported: float | None = None
        self.since_report = 0.0

    @property
    def cap(self) -> float | None:
        v = os.getenv("MAX_KEY_SPEND_USD", "").strip()
        return float(v) if v else None

    def estimate(self) -> float | None:
        return None if self.reported is None else self.reported + self.since_report

    def check(self) -> None:
        cap, est = self.cap, self.estimate()
        if cap is not None and est is not None and est >= cap:
            raise LLMError(f"Spend cap reached: the key has spent about ${est:.2f}, and "
                           f"MAX_KEY_SPEND_USD is ${cap:.2f}. No more LLM calls will be made.")

    def record(self, cost: float, reported_total: float | None) -> None:
        if reported_total is not None and (self.reported is None or reported_total > self.reported):
            self.reported, self.since_report = reported_total, cost
        else:
            self.since_report += cost


spend_guard = SpendGuard()
MAX_RETRIES = 3
BACKOFF_BASE_S = 4.0
BACKOFF_MAX_S = 40.0
REQUEST_TIMEOUT_S = 120.0


class LLMError(Exception):
    """Call failed in a way that retrying will not fix."""


@dataclass
class LLMResponse:
    message: dict  # assistant message in OpenAI format
    finish_reason: str
    cost_usd: float
    key_spend_usd: float | None
    prompt_tokens: int
    completion_tokens: int
    model: str
    citations: list[dict] | None = None  # web sources when web search was used


class RateLimiter:
    """Allow a set number of calls per minute across all sessions."""

    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self.calls: deque[float] = deque()
        self.lock = asyncio.Lock()

    async def wait(self, on_wait: Callable[[float], Awaitable[None]] | None = None) -> None:
        async with self.lock:
            while True:
                now = time.monotonic()
                while self.calls and now - self.calls[0] >= 60:
                    self.calls.popleft()
                if len(self.calls) < self.per_minute:
                    self.calls.append(now)
                    return
                delay = 60 - (now - self.calls[0]) + 0.1
                if on_wait:
                    await on_wait(delay)
                await asyncio.sleep(delay)


_limiter = RateLimiter(CALLS_PER_MINUTE)


def _retry_after(e: Exception) -> float | None:
    resp = getattr(e, "response", None)
    try:
        return float(resp.headers.get("retry-after")) if resp is not None else None
    except (TypeError, ValueError):
        return None


def _is_budget_error(e: Exception) -> bool:
    text = str(e).lower()
    return "budget" in text and ("exceed" in text or "max" in text)


def _to_message(msg) -> dict:
    out: dict = {"role": "assistant", "content": msg.content or ""}
    if msg.tool_calls:
        out["tool_calls"] = [{"id": tc.id, "type": "function",
                              "function": {"name": tc.function.name,
                                           "arguments": tc.function.arguments or "{}"}}
                             for tc in msg.tool_calls]
    return out


class LLMClient:
    def __init__(self, model: str | None = None, client: AsyncOpenAI | None = None):
        s = get_settings()
        self.model = model or s.llm_model
        self.client = client or AsyncOpenAI(base_url=s.llm_base_url, api_key=s.llm_api_key,
                                            max_retries=0, timeout=REQUEST_TIMEOUT_S)

    async def chat(self, messages: list[dict], tools: list[dict] | None = None,
                   tool_choice: str | None = None, max_tokens: int = 4000,
                   on_status: Callable[[str], Awaitable[None]] | None = None,
                   extra_body: dict | None = None, model: str | None = None) -> LLMResponse:
        async def waiting(delay: float):
            if on_status:
                await on_status(f"Waiting {delay:.0f}s for the LLM rate limit "
                                f"({CALLS_PER_MINUTE} calls/min).")

        kwargs: dict = {"model": model or self.model, "messages": messages,
                        "max_tokens": max_tokens}
        if extra_body:
            kwargs["extra_body"] = extra_body
        temperature = os.getenv("LLM_TEMPERATURE", "0")
        if temperature != "" and not kwargs["model"].startswith(("gpt-5", "o1", "o3", "o4")):
            kwargs["temperature"] = float(temperature)  # zero keeps runs repeatable
        if tools:
            kwargs["tools"] = tools
            if tool_choice:
                kwargs["tool_choice"] = tool_choice

        for attempt in range(MAX_RETRIES + 1):
            spend_guard.check()
            await _limiter.wait(waiting)
            try:
                raw = await self.client.chat.completions.with_raw_response.create(**kwargs)
                r = raw.parse()
                h = raw.headers
                choice = r.choices[0]
                cost = float(h.get("x-litellm-response-cost") or 0)
                spend_guard.record(cost, float(h["x-litellm-key-spend"]) if h.get("x-litellm-key-spend") else None)
                extra = getattr(choice.message, "model_extra", None) or {}
                cites = (extra.get("provider_specific_fields") or {}).get("citations") \
                    or extra.get("annotations")
                return LLMResponse(
                    message=_to_message(choice.message),
                    finish_reason=choice.finish_reason or "",
                    cost_usd=float(h.get("x-litellm-response-cost") or 0),
                    key_spend_usd=float(h["x-litellm-key-spend"]) if h.get("x-litellm-key-spend") else None,
                    prompt_tokens=getattr(r.usage, "prompt_tokens", 0) or 0,
                    completion_tokens=getattr(r.usage, "completion_tokens", 0) or 0,
                    model=model or self.model, citations=cites)
            except (openai.RateLimitError, openai.APIConnectionError, openai.APITimeoutError,
                    openai.InternalServerError) as e:
                if _is_budget_error(e):
                    raise LLMError("The LLM budget for this key is used up.") from e
                if attempt == MAX_RETRIES:
                    raise LLMError(f"LLM call failed after {MAX_RETRIES} retries: "
                                   f"{type(e).__name__}") from e
                delay = _retry_after(e) or min(BACKOFF_MAX_S,
                                               BACKOFF_BASE_S * 2 ** attempt) * (0.8 + 0.4 * random.random())
                if on_status:
                    await on_status(f"LLM {type(e).__name__}; retry {attempt + 1}/{MAX_RETRIES} "
                                    f"in {delay:.0f}s.")
                await asyncio.sleep(delay)
            except openai.APIStatusError as e:  # client errors, retrying will not help
                if _is_budget_error(e):
                    raise LLMError("The LLM budget for this key is used up.") from e
                raise LLMError(f"LLM request rejected ({e.status_code}): {str(e)[:300]}") from e
        raise LLMError("unreachable")
