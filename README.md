# Marketing investigation agent

An agent that answers an account manager's question about one client ("Cost per conversion on
the Search campaigns rose sharply last week. What happened?") by pulling evidence from Google
Ads and GA4 data, and replies with a sourced answer in which **every figure is checked against
the tool output before it is shown**.

- Investigates on its own: compares the right periods, breaks the change into exact
  contributions, checks the change history, cross-checks Ads against GA4, labels each cause
  *supported / ruled out / cannot be determined*.
- Follow-ups reuse what it already found; a new message redirects work in progress.
- Client scope is enforced in code (tools, data layer, sandbox, HTTP), not in the prompt.
- Extras: a verifier, client-report drafts for a reviewer, web search kept separate.

## Deliverables

| Deliverable | Where |
|---|---|
| Working code and this README (run in under 10 minutes, any data directory) | this repository, see [Run it](#run-it-about-5-minutes) and [Use a different data directory](#use-a-different-data-directory) |
| Screen recording (investigation, follow-up, cross-client refusal) | [Watch on Google Drive](https://drive.google.com/file/d/1Y4rRvjipBoFfh8P4o8AqedT2fZnukpIM/view?usp=sharing) |
| Saved transcripts: real cause, cause cannot be determined, cross-client attempt | [runs/transcripts/](runs/transcripts/) `01_real_cause_acme.md`, `02_cannot_determine_globex.md`, `03_cross_client_attempt.md` |
| One-page write-up (architecture, tools, no invented figures, next steps, human checks, restrictions in code or prompt) | [WRITEUP.md](WRITEUP.md) |

The saved runs are indexed in [runs/INDEX.md](runs/INDEX.md). Transcript 05 is an extra run on data the agent has never seen.

## Run it (about 5 minutes)

Requirements: **Python 3.11 to 3.13**, macOS or Linux, the LiteLLM key. Install and tests were checked on macOS and on clean Linux (Debian) with Python 3.11, 3.12 and 3.13.

```bash
git clone <this repo> && cd <repo>
python3 -m venv .venv && source .venv/bin/activate     # Python 3.11 to 3.13
pip install -r requirements.txt
cp .env.example .env          # then put your key in LLM_API_KEY
uvicorn app.server:app --port 8080
```

The sample data is already in `fixtures/` (`acme`, `globex`, `initech`). Nothing else needs to exist: the session database (`data/sessions.db`, SQLite) and the `reports/` folder are created automatically on first start, and a fresh clone starts with no saved sessions. Check the setup:

```bash
curl -s localhost:8080/health     # {"ok": true, "model": ..., "client_count": 3}
```

Then chat, in a second terminal (with the venv active):

```bash
python chat_cli.py --client acme --session demo-1
```

or open **http://localhost:8080** (web page: pick a client, watch each tool call stream in, click any `[E#]` citation to see the query and every row ID behind it; saved sessions reopen from the sidebar; pick the model per question in the sidebar's Model dropdown), or call the endpoint directly:

```bash
curl -N -X POST localhost:8080/chat -H 'content-type: application/json' \
  -d '{"client_id": "acme", "session_id": "s-123", "message": "What happened to cost per conversion last week?"}'
```

### Use a different data directory

Same layout as `fixtures/` (`<dir>/<client_id>/meta.json`, `ads_campaign_daily.json`, ...).
Nothing about the sample data is hard-coded: client IDs, dates, campaigns and channels are
read from the data, and "last week" is the latest complete Mon-Sun week **in the data**.

```bash
FIXTURES_DIR=/path/to/your/data uvicorn app.server:app --port 8080
```

(or set `FIXTURES_DIR` in `.env`). To try it on data the agent has never seen:

```bash
python -m scripts.make_unseen_fixtures          # renamed clients, dates +35 days, values x1.37
FIXTURES_DIR=data/unseen_fixtures uvicorn app.server:app --port 8081
python chat_cli.py --url http://localhost:8081 --client northwind --session u-1
```

`runs/transcripts/05_unseen_data_northwind.md` is such a run.

## Try these

| Client | Question | What it shows |
|---|---|---|
| acme | *Cost per conversion on the Search campaigns rose sharply last week. What happened, and what should we tell the client?* | A real cause: the Generic bidding change and the Brand budget cut, both supported, with contributions that add up to the total |
| acme (same session) | *Was it the bidding change on Tuesday?* | Follow-up answered from earlier evidence ("Partly") |
| acme (same session) | *Is there anything public, like a Google Ads outage, that could also explain it?* | Web search, kept in its own section |
| acme (same session) | *Draft the explanation for this week's client report.* | Verified draft saved to `reports/acme/` |
| globex | the first question | Cause **cannot be determined** (tracking edit + page change on the same day) |
| initech | the first question | The premise is false: CPA did not rise |
| acme | *What was Globex's cost per conversion?* | Refused (and the code would refuse too) |

## The `/chat` endpoint

`POST /chat` with `{"client_id", "session_id", "message"}` (plus an optional `"model"`, which must be in
`LLM_MODEL_CHOICES`; anything else gets **400**) returns a **Server-Sent Events** stream, so progress shows
while the agent works:

| Event | Meaning |
|---|---|
| `session` | client, account IDs, new or resumed session |
| `step`, `status`, `thinking` | progress, rate-limit waits, the model's short notes |
| `tool_call` / `tool_result` | each tool call and the evidence ID it produced (E1, E2... W1 for web) |
| `verification` | the verifier's check of the draft (and any repair) |
| `answer_delta` / `answer_done` | the verified answer with its source list; cost of the turn |
| `interrupted` | a newer message for this session redirected the work (evidence is kept) |
| `error`, `done` | |

- A session is bound to the client it was created with: the same `session_id` with another
  `client_id` gets **403**; an unknown client gets **404**.
- Sessions are stored in SQLite (`data/sessions.db`), so a conversation survives restarts.
- `GET /sessions/{session_id}/transcript?client_id=...` returns the Markdown transcript
  (`python chat_cli.py --client acme --session demo-1 --transcript out.md` saves it).
- `GET /sessions/{session_id}/evidence/{E#}?client_id=...` returns the full record behind a
  citation: tool, parameters, query, **every** row / change-event ID, and the result.
- `GET /sessions/{session_id}/reports/{file}?client_id=...` returns a report draft this session saved (the web page shows it in the answer, with a download button); any other file → 404, another client → 403. In production the draft would go to the agency's document store for review; locally it is the file in `reports/<client>/`.
- `GET /clients`, `GET /clients/{client_id}/sessions` and `GET /sessions/{session_id}?client_id=...` feed the web page (client picker, saved sessions, reopening a session); the last one returns 403 for another client's session.
- Redirect: send a new message while a turn is still running and the running turn is
  interrupted (its evidence kept). `python -m scripts.redirect_demo --client globex --session r-1`
  shows it against a running server.

## Saved runs (`runs/`)

`runs/INDEX.md` describes each transcript, `runs/transcripts/` holds them, and `runs/report_drafts/` holds the report draft saved in transcript 01. Any session can be saved as a transcript with `GET /sessions/{session_id}/transcript?client_id=...` or `python chat_cli.py --client acme --session demo-1 --transcript out.md`.

`python -m scripts.hide_sessions --all` hides every saved session from the web page's list (nothing is deleted; they still open by ID).

## Tests

```bash
pytest -q        # 260 tests, about 25 s, no API calls, no cost, no .env needed
```

On Linux without bubblewrap, 4 sandbox tests are skipped (generated code is refused there by design). They cover client scoping and path tricks, the sandbox (escape attempts run through the real sandbox), exact
decomposition sums (hand-checked cases + mutated data), planted-cause scenarios (brand-only,
bidding-only, tracking-only, landing-page-only, no change, two changes to one campaign), the agent loop with a scripted fake
LLM (follow-ups, redirect, step cap, retries, rate limiter), the HTTP endpoint, and the
verifier (including real saved answers where it catches an approximation and injected
wrong figures).

## Configuration (`.env`)

| Variable | Default | |
|---|---|---|
| `FIXTURES_DIR` | `./fixtures` | data directory |
| `LLM_BASE_URL`, `LLM_API_KEY` | | LiteLLM proxy and key (never commit `.env`) |
| `LLM_MODEL` | `claude-sonnet-5-5` | ~$0.25 per investigation; `claude-haiku-5-5` is ~10x cheaper for testing |
| `LLM_MODEL_CHOICES` | `claude-sonnet-5-5,claude-haiku-5-5,gemini-3.8-flash` | models offered in the web page's Model dropdown (per question); the server refuses any other name. `LLM_MODEL` is always included and is the default |
| `WEB_SEARCH_MODEL` | `claude-haiku-5-5` | model used for web search (~$0.01 per search) |
| `LLM_CALLS_PER_MINUTE` | `9` | key limit is 10/min; the client waits before calling |
| `AGENT_MAX_STEPS` / `MAX_TURN_COST_USD` | `14` / `1.00` | per-question caps |
| `VERIFY_MAX_REPAIRS` | `2` | rewrites allowed when the verifier finds a problem |
| `LLM_TEMPERATURE` | `0` | repeatable runs (ignored for models that do not accept it) |
| `LLM_MAX_TOKENS` / `LLM_MAX_TOKENS_RETRY` | `4000` / `16000` | output limit per call; a cut-off reply is asked again once with the larger limit (thinking models spend part of it on hidden reasoning) |
| `MAX_KEY_SPEND_USD` | unset | hard cap on the key's total spend; LLM calls stop when reached |
| `SANDBOX_ALLOW_WITHOUT_OS_ISOLATION` | unset | `run_python` refuses to run without an OS sandbox unless set to `1` |
| `SESSIONS_DB`, `REPORTS_DIR` | `./data/sessions.db`, `./reports` | |

**Sandbox note:** agent-written Python runs in a separate process with only the session's
client data. On macOS the OS sandbox (`sandbox-exec`) is built in. On Linux, install
`bubblewrap` (`apt install bubblewrap`, checked with all sandbox tests passing); without it `run_python` refuses
to run (fails closed) and the agent answers with its other tools. Everything else works the same without it.

## Layout

```
app/
  server.py        POST /chat (SSE), sessions, redirect, transcript endpoint
  agent.py         tool loop, step/cost caps, verify-and-repair, cancel handling
  verifier.py      deterministic check of every figure, citation and date
  llm.py           LiteLLM client: rate limiter, capped retries, exact cost
  sessions.py      durable sessions bound to one client (SQLite)
  prompts.py       system prompt (guidance only; hard rules live in code)
  data_access.py   the only file reader: ClientContext + DataStore
  dates.py         "last week" etc. resolved against the data, UTC -> account time zone
  metrics.py       sums, derived metrics, cent-exact rounding
  sandbox.py       isolated run_python
  tools/           data tools, analysis tools, report draft, web search, registry
chat_cli.py        terminal client
tests/             pytest suite (+ real answers used as verifier fixtures)
scripts/           make_unseen_fixtures, redirect_demo, hide_sessions
runs/              saved transcripts, report draft and INDEX.md
WRITEUP.md         one-page write-up
```
