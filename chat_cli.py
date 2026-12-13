"""Command line chat client for the chat endpoint, see the README for usage."""
from __future__ import annotations

import argparse
import json
import sys

import httpx

DIM, BOLD, CYAN, YELLOW, RED, RESET = "\033[2m", "\033[1m", "\033[36m", "\033[33m", "\033[31m", "\033[0m"


def show(event: str, data: dict) -> None:
    if event == "session":
        kind = "new" if data["new_session"] else f"resumed, {data['turns_before']} earlier turn(s)"
        print(f"{DIM}session {data['session_id']} · client {data['client_id']} "
              f"({data['account'].get('client_name')}) · {kind}{RESET}")
        if data.get("redirected_previous_turn"):
            print(f"{YELLOW}(previous request was still running: redirected){RESET}")
    elif event == "step":
        print(f"{DIM}— step {data['step']}/{data['max_steps']}{RESET}")
    elif event == "status":
        print(f"{YELLOW}{data['message']}{RESET}")
    elif event == "thinking":
        print(f"{DIM}{data['text'].strip()}{RESET}")
    elif event == "tool_call":
        print(f"{CYAN}→ {data['name']}{RESET} {DIM}{json.dumps(data['arguments'])[:200]}{RESET}")
    elif event == "tool_result":
        if "error" in data:
            print(f"  {RED}✗ {data.get('error_type')}: {data['error'][:200]}{RESET}")
        else:
            print(f"  {DIM}✓ {data.get('evidence_id')}{RESET}")
    elif event == "verification":
        if data["ok"]:
            print(f"{DIM}✓ verifier: {data['figures_checked']} figures match the evidence{RESET}")
        else:
            print(f"{YELLOW}✗ verifier (attempt {data['attempt']}): {len(data['errors'])} problem(s): "
                  f"{'; '.join(e[:90] for e in data['errors'][:3])}{RESET}")
    elif event == "answer_delta":
        sys.stdout.write(data["text"])
        sys.stdout.flush()
    elif event == "answer_done":
        print(f"\n{DIM}[cost ${data['cost_usd']:.4f} this answer, {data['llm_calls']} LLM calls; "
              f"session ${data['session_cost_usd']:.4f}; key spend so far ${data.get('key_spend_usd')} "
              f"(proxy-reported, may lag)]{RESET}")
    elif event == "interrupted":
        print(f"{YELLOW}(interrupted by a newer message; evidence kept: {data['evidence_ids']}){RESET}")
    elif event == "error":
        print(f"{RED}error: {data['message']}{RESET}")


def send(base: str, client: str, session: str, message: str) -> None:
    body = {"client_id": client, "session_id": session, "message": message}
    with httpx.stream("POST", f"{base}/chat", json=body, timeout=None) as r:
        if r.status_code != 200:
            print(f"{RED}HTTP {r.status_code}: {r.read().decode()}{RESET}")
            return
        event = None
        for line in r.iter_lines():
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: ") and event:
                show(event, json.loads(line[6:]))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--client", required=True)
    ap.add_argument("--session", required=True)
    ap.add_argument("-m", "--message")
    ap.add_argument("--url", default="http://localhost:8080")
    ap.add_argument("--transcript", help="save the session transcript (Markdown) to this file")
    a = ap.parse_args()
    if a.transcript:
        r = httpx.get(f"{a.url}/sessions/{a.session}/transcript", params={"client_id": a.client})
        if r.status_code != 200:
            sys.exit(f"HTTP {r.status_code}: {r.text}")
        with open(a.transcript, "w") as f:
            f.write(r.text)
        print(f"saved {a.transcript}")
        return
    if a.message:
        send(a.url, a.client, a.session, a.message)
        return
    print(f"{BOLD}Chat with the agent about {a.client}. Ctrl-D to quit.{RESET}")
    while True:
        try:
            msg = input(f"\n{BOLD}you>{RESET} ").strip()
        except EOFError:
            break
        if msg:
            send(a.url, a.client, a.session, msg)


if __name__ == "__main__":
    main()
