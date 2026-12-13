"""Web search for public context, kept apart from client data and never sent client details."""
from __future__ import annotations

import os
import re

from .base import ToolContext, ToolError, ToolOutput

WEB_SEARCH_MODEL = os.getenv("WEB_SEARCH_MODEL", "claude-haiku-5-5")
SYSTEM = ("You are a research assistant. Search the web and report only what the sources "
          "say, with dates, in 3-5 short sentences. If nothing relevant is found, say so "
          "plainly. Do not speculate.")


def check_query(ctx: ToolContext, query: str) -> str:
    q = (query or "").strip()
    if not q:
        raise ToolError("Empty query.")
    if len(q) > 200:
        raise ToolError("Query too long (max 200 characters).")
    p = ctx.profile
    private = [ctx.store.ctx.client_id, p.get("client_name"), p.get("google_ads_customer_id"),
               p.get("ga4_property"), (p.get("ga4_property") or "").split("/")[-1]]
    for item in filter(None, private):
        if len(item) >= 3 and item.lower() in q.lower():
            raise ToolError("Refused: web queries must not contain the client's name, IDs or "
                            "account numbers. Search for public context only (e.g. 'Google Ads "
                            "outage December 2026').")
    if re.search(r"\d+\.\d{2}\b", q):
        raise ToolError("Refused: web queries must not contain the client's figures.")
    return q


async def web_search(ctx: ToolContext, query: str) -> ToolOutput:
    q = check_query(ctx, query)
    if ctx.llm is None:
        raise ToolError("Web search is not available in this context.")
    resp = await ctx.llm.chat(
        [{"role": "system", "content": SYSTEM}, {"role": "user", "content": q}],
        max_tokens=2000, model=WEB_SEARCH_MODEL,
        extra_body={"web_search_options": {"search_context_size": "low"}})
    sources, seen = [], set()
    for group in resp.citations or []:
        for c in group if isinstance(group, list) else [group]:
            url = (c or {}).get("url")
            if url and url not in seen:
                seen.add(url)
                sources.append({"title": c.get("title"), "url": url,
                                "quote": (c.get("cited_text") or "")[:200]})
    summary = (resp.message.get("content") or "").strip() or "No result."
    return ToolOutput(
        result={"query": q, "summary": summary, "sources": sources[:8],
                "note": "PUBLIC WEB CONTEXT: third-party information, not the client's data "
                        "and not verified by our tools. Cite as [W#] only in a separate "
                        "'Public context' section."},
        query=f"Web search via {WEB_SEARCH_MODEL} (LiteLLM web_search_options): {q!r}",
        sources={"web": [s["url"] for s in sources[:8]]},
        params={"query": q}, prefix="W")
