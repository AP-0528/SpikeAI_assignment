"""HTTP server, the chat endpoint streams progress and the answer as server sent events."""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel

from .agent import Agent
from .config import get_settings, model_choices
from .data_access import ClientContext, ClientNotFound, DataStore, list_client_ids
from .sessions import SessionClientMismatch, SessionError, SessionStore
from .tools.report import reports_dir
from .transcript import transcript_markdown

app = FastAPI(title="Marketing investigation agent")
store = SessionStore()
_agent: Agent | None = None


def get_agent() -> Agent:
    global _agent
    if _agent is None:
        _agent = Agent(store)
    return _agent


class ChatRequest(BaseModel):
    client_id: str
    session_id: str
    message: str
    model: str | None = None  # optional, must be one of the allowed models


@dataclass
class Runtime:
    """Running turn of one session, only one at a time."""
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    task: asyncio.Task | None = None


_runtimes: dict[str, Runtime] = {}


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def config_problem() -> str | None:
    s = get_settings()
    if not s.llm_api_key or not s.llm_base_url:
        return "LLM_API_KEY and LLM_BASE_URL must be set (copy .env.example to .env)."
    if not s.fixtures_dir.is_dir():
        return f"FIXTURES_DIR {s.fixtures_dir} does not exist."
    return None


@app.get("/health")
def health():
    s = get_settings()
    problem = config_problem()
    return {"ok": problem is None, "problem": problem, "model": s.llm_model,
            "model_choices": model_choices(),
            "fixtures_dir": str(s.fixtures_dir), "client_count": len(list_client_ids(s.fixtures_dir))}


@app.post("/chat")
async def chat(req: ChatRequest):
    problem = config_problem()
    if problem:
        return JSONResponse({"error": problem}, status_code=503)
    message = req.message.strip()
    if not message:
        return JSONResponse({"error": "message is empty"}, status_code=400)
    # Only allowed model names are accepted.
    if req.model is not None and req.model not in model_choices():
        return JSONResponse({"error": f"Model {req.model!r} is not available. Choose one of: "
                                      f"{', '.join(model_choices())}."}, status_code=400)
    # Client must exist on disk with the exact folder name.
    try:
        ctx = ClientContext.open(req.client_id, get_settings().fixtures_dir)
    except ClientNotFound:
        return JSONResponse({"error": f"Unknown client_id {req.client_id!r}."}, status_code=404)
    meta = DataStore(ctx).meta()
    account = {k: meta.get(k) for k in ("client_name", "google_ads_customer_id", "ga4_property")}
    # Session must belong to this client.
    try:
        session, created = store.open(req.session_id, req.client_id, account)
    except SessionClientMismatch as e:
        return JSONResponse({"error": str(e)}, status_code=403)
    except SessionError as e:
        return JSONResponse({"error": str(e)}, status_code=400)

    rt = _runtimes.setdefault(req.session_id, Runtime())
    redirected = bool(rt.task and not rt.task.done())
    if redirected:
        rt.task.cancel()  # redirect the running turn
    queue: asyncio.Queue = asyncio.Queue()

    async def emit(event: str, data: dict) -> None:
        await queue.put((event, data))

    async def run() -> None:
        async with rt.lock:  # wait for the cancelled turn to save
            s = store.get(req.session_id)  # reload so the interrupted work is included
            try:
                await get_agent().run_turn(s, message, emit, model=req.model)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # never leave the stream hanging
                await emit("error", {"message": f"{type(e).__name__}: {e}"})
            finally:
                await emit("done", {})

    task = asyncio.create_task(run())
    rt.task = task

    async def stream():
        yield sse("session", {"session_id": req.session_id, "client_id": req.client_id,
                              "account": account, "new_session": created,
                              "turns_before": len(session.turns),
                              "redirected_previous_turn": redirected})
        while True:
            event, data = await queue.get()
            yield sse(event, data)
            if event in ("done", "interrupted"):
                break

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _owned_session(session_id: str, client_id: str):
    s = store.get(session_id)
    if not s:
        return None, JSONResponse({"error": "No such session."}, status_code=404)
    if s.client_id != client_id:
        return None, JSONResponse({"error": "This session belongs to a different client."},
                                  status_code=403)
    return s, None


@app.get("/clients")
def clients():
    """Clients on disk for the picker, data access is still checked per session."""
    s = get_settings()
    out = []
    for cid in list_client_ids(s.fixtures_dir):
        try:
            meta = DataStore(ClientContext.open(cid, s.fixtures_dir)).meta()
        except Exception:
            meta = {}
        out.append({"client_id": cid, "client_name": meta.get("client_name") or cid,
                    **{k: meta.get(k) for k in ("google_ads_customer_id", "ga4_property",
                                                "currency", "data_start", "data_end")}})
    return out


@app.get("/clients/{client_id}/sessions")
def client_sessions(client_id: str):
    """Saved sessions for this client, newest first."""
    try:
        ClientContext.open(client_id, get_settings().fixtures_dir)
    except ClientNotFound:
        return JSONResponse({"error": f"Unknown client_id {client_id!r}."}, status_code=404)
    return store.list_for_client(client_id)


def _steps(turn) -> list[dict]:
    """Tool calls and results of a finished turn, rebuilt from stored messages."""
    results = {m.get("tool_call_id"): m.get("content") or "" for m in turn.messages
               if m.get("role") == "tool"}
    steps = []
    for m in turn.messages:
        for tc in m.get("tool_calls") or []:
            try:
                args = json.loads(tc["function"].get("arguments") or "{}")
            except ValueError:
                args = {}
            try:
                res = json.loads(results.get(tc["id"]) or "{}")
            except ValueError:
                res = {}
            steps.append({"name": tc["function"]["name"], "arguments": args,
                          "evidence_id": res.get("evidence_id"),
                          "error": (res.get("error") or "")[:300] or None})
    return steps


def _saved_reports(turn) -> list[str]:
    """Report drafts this turn saved."""
    names = []
    for m in turn.messages:
        if m.get("role") != "tool":
            continue
        try:
            r = json.loads(m.get("content") or "{}")
        except ValueError:
            continue
        saved = (r.get("result") or {}).get("saved_to") if isinstance(r, dict) else None
        if saved:
            names.append(Path(saved).name)
    return names


@app.get("/sessions/{session_id}/reports/{name}")
def report_draft(session_id: str, name: str, client_id: str, download: bool = False):
    """Serve a report draft this session saved, only to its own client."""
    s, err = _owned_session(session_id, client_id)
    if err:
        return err
    if name not in {n for t in s.turns for n in _saved_reports(t)}:
        return JSONResponse({"error": "No report draft with that name in this session."},
                            status_code=404)
    path = reports_dir() / s.client_id / name
    if not path.is_file():
        return JSONResponse({"error": "The draft file is no longer on disk."}, status_code=404)
    headers = {"Content-Disposition": f'attachment; filename="{name}"'} if download else {}
    return PlainTextResponse(path.read_text(), media_type="text/markdown; charset=utf-8",
                             headers=headers)


@app.get("/sessions/{session_id}")
def session_history(session_id: str, client_id: str):
    """Turns of a saved session so the page can reopen it, own client only."""
    s, err = _owned_session(session_id, client_id)
    if err:
        return err
    turns = []
    for t in s.turns:
        v = t.verification or {}
        final = v.get("final") or {}
        turns.append({"id": t.id, "user": t.user, "status": t.status, "model": t.model,
                      "shown": t.shown, "cost_usd": round(t.cost_usd, 4), "llm_calls": t.llm_calls,
                      "started_at": t.started_at, "steps": _steps(t), "reports": _saved_reports(t),
                      "verification": {"ok": final.get("ok"),
                                       "figures_checked": final.get("figures_checked"),
                                       "repairs": v.get("repairs", 0),
                                       "attempts": [{"ok": a.get("ok"),
                                                     "figures_checked": a.get("figures_checked"),
                                                     "errors": [e.get("message") for e in
                                                                (a.get("errors") or [])][:3]}
                                                    for a in v.get("attempts") or []]}})
    return {"session_id": s.session_id, "client_id": s.client_id, "account": s.account,
            "created_at": s.created_at, "cost_usd": round(s.cost_usd, 4), "turns": turns}


@app.get("/sessions/{session_id}/transcript")
def transcript(session_id: str, client_id: str):
    s, err = _owned_session(session_id, client_id)
    return err or PlainTextResponse(transcript_markdown(s), media_type="text/markdown")


@app.get("/sessions/{session_id}/evidence/{evidence_id}")
def evidence_record(session_id: str, evidence_id: str, client_id: str):
    """Full evidence record behind a citation with every row id used."""
    s, err = _owned_session(session_id, client_id)
    if err:
        return err
    try:
        ev = s.evidence.get(evidence_id)
    except KeyError:
        return JSONResponse({"error": f"No evidence {evidence_id} in this session."}, status_code=404)
    return {"id": ev.id, "tool": ev.tool, "params": ev.params, "query": ev.query,
            "sources": ev.sources, "result": ev.result, "created_at": ev.created_at}


@app.get("/", response_class=HTMLResponse)
def index():
    return (Path(__file__).parent / "static" / "index.html").read_text()
