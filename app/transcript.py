"""Turn a saved session into a readable transcript."""
from __future__ import annotations

import json

from .sessions import Session


def _short(obj, n: int = 600) -> str:
    text = json.dumps(obj, default=str, separators=(",", ":"))
    return text if len(text) <= n else text[:n] + " …"


def transcript_markdown(s: Session) -> str:
    out = [f"# Transcript: session `{s.session_id}`",
           f"- Client: `{s.client_id}` ({s.account.get('client_name')}), Google Ads "
           f"{s.account.get('google_ads_customer_id')}, GA4 {s.account.get('ga4_property')}",
           f"- Created: {s.created_at}",
           f"- Total LLM cost: ${s.cost_usd:.4f}", ""]
    for t in s.turns:
        out += [f"## Turn {t.id} ({t.status}{', ' + t.model if t.model else ''})",
                f"**User:** {t.user}", "",
                f"<details><summary>Agent steps ({t.llm_calls} LLM calls, "
                f"${t.cost_usd:.4f})</summary>", ""]
        results = {m["tool_call_id"]: m for m in t.messages if m.get("role") == "tool"}
        for m in t.messages:
            if m.get("role") == "user" and "VERIFICATION FAILED" in (m.get("content") or ""):
                out.append("- 🔎 **Verifier rejected the draft and sent it back:**")
                out += [f"  > {l}" for l in m["content"].splitlines() if l.startswith("- ")]
                continue
            if m.get("role") != "assistant":
                continue
            if m.get("content") and not m.get("tool_calls") and m is not t.messages[-1]:
                out.append(f"- ✏️ Draft answer (rejected): `{_short(m['content'], 300)}`")
            if m.get("content") and m.get("tool_calls"):
                out.append(f"> {m['content'].strip()}")
            for tc in m.get("tool_calls") or []:
                out.append(f"- **{tc['function']['name']}** `{tc['function']['arguments']}`")
                r = results.get(tc["id"])
                if r:
                    data = json.loads(r["content"])
                    if "error" in data:
                        out.append(f"  - error ({data.get('error_type')}): {data['error'][:400]}")
                    else:
                        out.append(f"  - {data.get('evidence_id')}: {data.get('query', '')[:300]}")
                        out.append(f"  - result: `{_short(data.get('result'))}`")
        out += ["", "</details>", ""]
        if t.verification and t.verification.get("attempts"):
            steps = []
            for k, a in enumerate(t.verification["attempts"], start=1):
                if a["ok"]:
                    steps.append(f"draft {k} ✓ {a['figures_matched']}/{a['figures_checked']} figures match")
                else:
                    steps.append(f"draft {k} ✗ {len(a['errors'])} problem(s): "
                                 + "; ".join(e["message"] for e in a["errors"][:4]))
            out += ["**Verification:** " + " → ".join(steps), ""]
        if t.shown:
            out += ["**Agent:**", "", t.shown, ""]
            cited = [e for e in dict.fromkeys(t.evidence_ids) if e]
            if cited:
                out += ["<details><summary>Every row / change-event ID behind this turn's "
                        "evidence</summary>", ""]
                for eid in cited:
                    try:
                        ev = s.evidence.get(eid)
                    except KeyError:
                        continue
                    for ds, ids in ev.sources.items():
                        if ids:
                            out.append(f"- {eid} · {ds} ({len(ids)}): {', '.join(ids)}")
                out += ["", "</details>", ""]
        elif t.error:
            out += [f"**Error:** {t.error}", ""]
    return "\n".join(out)
