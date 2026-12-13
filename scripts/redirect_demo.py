"""Show a mid task redirect against a running server."""
from __future__ import annotations

import argparse
import asyncio
import json

import httpx

FIRST = ("Cost per conversion on the Search campaigns rose sharply last week. What happened, "
         "and what should we tell the client?")
SECOND = ("Actually, stop the full investigation. Just tell me whether the new pricing page is "
          "converting worse than the old one, using what you have already pulled.")


async def stream(client, url, body, name, out, after_tools=None, ready=None):
    async with client.stream("POST", url, json=body, timeout=None) as r:
        event = None
        tools = 0
        async for line in r.aiter_lines():
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: ") and event:
                data = json.loads(line[6:])
                out.append((name, event, data))
                if event == "tool_result":
                    tools += 1
                    if after_tools and tools >= after_tools and ready and not ready.is_set():
                        ready.set()
                if event in ("done", "interrupted"):
                    break


async def main(url, client_id, session):
    out: list = []
    ready = asyncio.Event()
    async with httpx.AsyncClient() as c:
        first = asyncio.create_task(stream(c, f"{url}/chat", {"client_id": client_id,
                                    "session_id": session, "message": FIRST}, "first", out, 3, ready))
        await ready.wait()  # the agent is still investigating
        await stream(c, f"{url}/chat", {"client_id": client_id, "session_id": session,
                                        "message": SECOND}, "second", out)
        await first
    for name, event, data in out:
        if event in ("tool_call", "tool_result", "interrupted", "verification", "session",
                     "answer_done", "status"):
            brief = {k: data[k] for k in ("name", "evidence_id", "message", "redirected_previous_turn",
                                          "evidence_ids", "ok", "figures_checked") if k in data}
            print(f"[{name}] {event} {brief}")
    print("\n" + "".join(d["text"] for n, e, d in out if n == "second" and e == "answer_delta"))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8080")
    ap.add_argument("--client", required=True)
    ap.add_argument("--session", required=True)
    a = ap.parse_args()
    asyncio.run(main(a.url, a.client, a.session))
