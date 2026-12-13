"""Citations and the source list, written by code and never by the model."""
from __future__ import annotations

import json
import re


CITE_RE = re.compile(r"\[\s*([EW]\d+(?:\s*[,;]\s*[EW]\d+)*)\s*\]")  # matches citations like E1 or E2, W1


def cited_ids(text: str) -> list[str]:
    """Cited evidence ids in order, including bare ids in tables."""
    ids = []
    for group in CITE_RE.findall(text):
        ids += re.findall(r"[EW]\d+", group)
    for line in text.splitlines():
        if line.lstrip().startswith("|"):
            ids += re.findall(r"(?<![\w\[])[EW]\d+\b", line)
    return list(dict.fromkeys(ids))


def build_sources(evidence, answer: str, full: bool = False,
                  session_id: str | None = None) -> tuple[str, list[str]]:
    """Build the source list from the cited evidence."""
    cited = cited_ids(answer)
    lines, web = [], []
    for eid in cited:
        try:
            ev = evidence.get(eid)
        except KeyError:
            lines.append(f"- **{eid}**: not found in this session's evidence.")
            continue
        if eid.startswith("W"):
            links = "; ".join(f"[{x.get('title') or x['url']}]({x['url']})"
                              for x in ev.result.get("sources", [])) or "no links returned"
            web.append(f"- **{eid}** web search {ev.params.get('query')!r}: {links}")
            continue
        rows = "; ".join(
            f"{ds}: {s['rows']} rows" + (f" (first {s['first']}, last {s['last']}; not a "
                                         f"contiguous range)" if "first" in s
                                         else f" ({', '.join(s.get('ids', []))})" if s.get("ids") else "")
            for ds, s in ev.source_summary().items())
        if session_id and any("first" in s for s in ev.source_summary().values()):
            rows += f" · every ID: `GET /sessions/{session_id}/evidence/{eid}`"
        query = ev.query if full or len(ev.query) <= 400 else ev.query[:400] + " …"
        lines.append(f"- **{eid}** `{ev.tool}` {json.dumps(ev.params, default=str)[:None if full else 300]}\n"
                     f"  - Query: {query}\n  - Rows: {rows or 'derived from the profile'}")
    out = ""
    if lines:
        out += "\n\n---\n**Sources (client data)**\n" + "\n".join(lines)
    if web:
        out += ("\n\n**Public web sources (not client data, not verified by our tools)**\n"
                + "\n".join(web))
    return out, cited
