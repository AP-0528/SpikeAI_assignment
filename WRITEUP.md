# Write-up: marketing investigation agent

## Architecture and framework

A FastAPI server exposes `POST /chat` and streams progress as server-sent events. Each session is stored in SQLite and bound to one client when it is created. The agent loop sends the conversation and tool schemas to the model, runs the tools it asks for, and saves every result as numbered evidence (E1, E2, and W1 for web). Before an answer is shown, a verifier written in plain code checks it against that evidence and sends it back for a rewrite at most twice. The source list under each answer is written by code, not the model.

## Tools and why

- **Data:** `ads_campaign_metrics`, `ads_keyword_metrics`, `ga4_source_medium`, `ga4_landing_page`, `ads_change_history`. Filtering and grouping happen in code, GA4 never returns a paid plus non-paid total, and change events come in the account's time zone with their campaign.
- **`compare_periods`:** any two periods on any dataset.
- **`decompose_cpa_change`:** splits a cost-per-conversion change into each campaign's spend and conversion effects with Shapley values, which add up exactly to the total. It also compares the move with the account's own history, which catches a false premise.
- **`change_impact`:** before and after one change against unchanged campaigns, or the campaign's own history when that control is thin, with clean windows and a label suggested by code.
- **`attribute_change`:** the model assigns parts of the split to causes; code checks each label, adds up the contributions, names what is not assigned and builds the causes table.
- **`crosscheck_ads_vs_ga4`:** Ads conversions against GA4 google / cpc day by day; spots tracking shifts and splits the change into measurement and real.
- **`run_python`** for questions no tool covers (sandboxed), **`recall_evidence`** for follow-ups, **`save_report_draft`**, **`web_search`**.

## How the agent is stopped from inventing figures

1. Tools do all arithmetic, from unrounded values, rounded once for display.
2. Every tool result is evidence with its parameters, a plain query description and every row or change-event ID.
3. The verifier checks every number exactly against the evidence and rejects approximations, missing citations, out-of-range dates and web citations outside the web section. It also checks claims: the causes table must match `attribute_change`, a campaign that moved 10% or more cannot be called steady, and nothing may be called unexplained. In the saved runs it caught "Search - Brand was no change" (transcript 02) and refused a report draft containing 409 and 332.6 (transcript 01). Anything still wrong after two rewrites is shown with a warning list, never silently.
4. Report drafts are saved only if they pass the same check.

## Restrictions: enforced in code or only in the prompt

| Restriction | Where |
|---|---|
| Session bound to one client; another client gets 403, unknown IDs and path tricks get 404 | Code: `sessions.py`, `server.py` |
| Every tool call checked against the session's client | Code: `registry.run_tool` |
| Files read only from that client's folder; dataset names whitelisted | Code: `data_access.py` |
| Generated code sees only this client's data (own process, OS sandbox, audit hook, empty environment); it refuses to run without an OS sandbox | Code: `sandbox.py` |
| Figures exact, no approximations, citations exist, causes table matches, no false "steady" or "unexplained" | Code: `verifier.py` |
| Contributions plus not-assigned equal the total; ruled-out causes get nothing | Code: analysis tools |
| Labels suggested by code; the model may only keep one or downgrade it with a reason; a consistency check downgrades labels whose two estimates disagree | Code: `change_impact`, `attribute_change` |
| Paid and non-paid GA4 never added; Ads vs GA4 uses google / cpc only | Code: `tools/base.py` |
| Dates resolved from the data; out-of-range dates are errors, never zeros | Code: `dates.py` |
| Web results kept separate; queries containing the client's name, IDs or figures refused | Code: `web.py` |
| Rate limit, retries, step and per-question cost caps; model picked only from an allowlist | Code: `llm.py`, `agent.py`, `server.py` |
| Investigation order, premise check, reuse of evidence, answer shape, polite refusals | Prompt |
| Whether to downgrade a label; client message wording; "Yes / Partly / No" and "primary" matching the table | Prompt (the numbers are checked in code) |

## What I would build next

- Now the chatbot answers the client's queries in theory with numbers  only, it is a little difficult for the user to understand everything by just reading it, it would be really helpful if some visuals like graphs or charts with the numbers and comparisons could be shown.
- Now inside a chat thread when you open a source dropdown in an answer given by the chatbot, the json looks raw, it can be improved by making it more human readable and understable.

## What I would not trust it to do without a human

- **Send anything to the client.** It writes drafts with a reviewer checklist.
- **Change the account.** It has no write tools.
- **Treat "supported" as proven.** Labels rest on fixed thresholds and short windows.
- **Judge context the data lacks**, such as promotions, stock-outs or outages.
- **Rely on web results**, which are third-party and unverified.
