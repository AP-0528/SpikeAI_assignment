"""Saves a client report draft to a file, only after it passes the verifier."""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from ..sources import build_sources, cited_ids
from ..verifier import verify
from .base import ToolContext, ToolError, ToolOutput


def reports_dir() -> Path:
    return Path(os.getenv("REPORTS_DIR", "./reports")).resolve()


def save_report_draft(ctx: ToolContext, title: str, summary_markdown: str) -> ToolOutput:
    summary = (summary_markdown or "").strip()
    if not summary:
        raise ToolError("summary_markdown is empty.")
    result = verify(summary, ctx.evidence, ctx.profile)
    if not result.ok:
        raise ToolError("Draft NOT saved: " + result.feedback())
    cited = cited_ids(summary)
    if not any(c.startswith("E") for c in cited):
        raise ToolError("Draft NOT saved: cite the client evidence ([E#]) behind the figures.")

    p = ctx.profile
    now = datetime.now(timezone.utc)
    slug = re.sub(r"[^a-z0-9]+", "-", (title or "client-report").lower()).strip("-")[:40] or "report"
    folder = reports_dir() / ctx.store.ctx.client_id
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{now:%Y%m%d-%H%M%S}_{ctx.session_id}_{slug}.md"
    if not str(path.resolve()).startswith(str(folder.resolve())):
        raise ToolError("Invalid report path.")

    sources, _ = build_sources(ctx.evidence, summary, full=True)
    details = []
    for eid in cited:
        ev = ctx.evidence.get(eid)
        body = json.dumps(ev.result, indent=1, default=str)
        if len(body) > 6000:
            body = body[:6000] + "\n… (truncated; full record in the session store)"
        rows = "; ".join(f"{ds}: {', '.join(ids)}" for ds, ids in ev.sources.items() if ids)
        details.append(f"<details><summary>{eid} · {ev.tool}</summary>\n\n"
                       f"Query: {ev.query}\n\nRow / event IDs: {rows or 'n/a'}\n\n"
                       f"```json\n{body}\n```\n</details>")
    lw = p.get("periods", {}).get("last_week", {})
    text = f"""# {title or 'Client report'}

> **DRAFT: needs reviewer approval before it is sent to the client.**

| | |
|---|---|
| Client | {p.get('client_name')} (`{p.get('client_id')}`) |
| Google Ads account | {p.get('google_ads_customer_id')} |
| GA4 property | {p.get('ga4_property')} |
| Last complete week in the data | {lw.get('start')} to {lw.get('end')} |
| Prepared | {now:%Y-%m-%d %H:%M} UTC by the investigation agent, session `{ctx.session_id}` |
| Automatic verification | ✅ {result.figures_checked} figures checked against tool results; all match |

## Summary for the client

{summary}
{sources}

## Evidence behind each source

{chr(10).join(details)}

## Reviewer checklist

- [ ] The summary answers the client's question and the periods are right.
- [ ] Each cause's label (supported / ruled out / cannot be determined) is fair given the evidence.
- [ ] Caveats (tracking changes, Ads vs GA4 gaps, short windows) are stated.
- [ ] Any public web context is clearly separate and relevant.
- [ ] Approved by: ____________________  Date: __________
"""
    path.write_text(text)
    rel = os.path.relpath(path, Path.cwd())
    return ToolOutput(result={"saved_to": rel, "figures_checked": result.figures_checked,
                              "cited": cited, "status": "draft saved; needs reviewer approval"},
                      query=f"Wrote report draft to {rel}", sources={}, params={"title": title},
                      record=False)
