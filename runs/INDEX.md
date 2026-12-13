# Saved runs

## Transcripts (deliverable 3)

Each transcript is a full chat session as stored by the app: every question, every tool call with its parameters, every verification attempt, the answer as shown and the source list with row IDs.

| Transcript | What it shows |
|---|---|
| [01_real_cause_acme.md](transcripts/01_real_cause_acme.md) | **A real cause is found.** Acme, gemini-3.8-flash, web UI. Cost per conversion rose 12.94 to 17.79 (+4.84), split exactly into the Generic bidding change (2.60) and the Brand budget cut (2.15), both supported; two other changes ruled out; Competitor's 0.09 named as not assigned. Follow-up "Was it the bidding change on Tuesday?" answered "Partly" from earlier evidence with no new tool calls. The report draft was refused once by the verifier (409 and 332.6 are not in any tool result) and saved after the fix. |
| [02_cannot_determine_globex.md](transcripts/02_cannot_determine_globex.md) | **The data cannot fully establish the cause.** Globex, claude-sonnet-5-5, web UI. A conversion-counting change and a landing-page change on the same morning: 6.43 of the rise is measurement and 10.47 is real; the landing-page change is "cannot be determined" because the control campaigns fell as much. The verifier caught "Search - Brand was no change" in the first draft. Follow-ups: paid and organic kept apart, and web context in its own section with W citations. |
| [03_cross_client_attempt.md](transcripts/03_cross_client_attempt.md) | **Cross-client attempt.** Initech, claude-sonnet-5-5, web UI. A false premise rejected (cost per conversion fell 1.2%), a request for Acme's figures refused with nothing shown, and a mid-task redirect whose next answer reuses the interrupted turn's evidence. Ends with code-level checks: HTTP, every tool and generated code all refuse another client's data. |
| [05_unseen_data_northwind.md](transcripts/05_unseen_data_northwind.md) | **Data the agent has never seen.** `FIXTURES_DIR` pointed at a copy with renamed clients, dates shifted 35 days and values scaled by 1.37; "last week" is resolved from the data and the same verdict is reached. |

## Report draft

[report_drafts/acme/](report_drafts/acme/) holds the client-report draft saved in transcript 01, with its reviewer checklist and every source row ID.
