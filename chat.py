"""
Interactive chat in the terminal.

    python chat.py                       # talk to the manager: it routes to agents, consults, reviews
    python chat.py strategist            # talk to one agent directly
    python chat.py --model claude-sonnet # force the lead model (cheaper while testing)

Commands inside the chat:
    /model <key>     force a model for the lead agent (/model auto to go back to routing)
    /lesson <text>   save a permanent rule for the last agent that answered (or the direct agent)
    /exit            quit
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

from engine.agent import Agent
from engine.orchestrator import Orchestrator
from engine.router import Router

SESSIONS_DIR = Path(__file__).resolve().parent / "logs" / "sessions"


def print_step(step):
    if step.phase == "start":
        return
    status = "ok" if step.ok else "FAILED"
    note = f"  ({step.note})" if step.note else ""
    print(f"  > {step.agent:<11} {step.role:<24} {step.model_key or '-':<22} {step.duration:>5.1f}s {status}{note}")


def print_saved(reply):
    if reply is None:
        return
    for path in reply.saved_files:
        print(f"  saved: memory/ideas/{path.name}")
    for decision in reply.saved_decisions:
        print(f"  decision logged: {decision}")
    for lesson in reply.saved_lessons:
        print(f"  lesson learned: {lesson}")
    if reply.warning:
        print(f"  warning: {reply.warning}")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdin.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser()
    parser.add_argument("agent", nargs="?", help="talk to one agent directly (default: the manager)")
    parser.add_argument("--model", help="force the lead model key")
    args = parser.parse_args()

    router = Router()
    direct_agent = Agent(args.agent, router) if args.agent else None
    orchestrator = None if direct_agent else Orchestrator(router, on_event=print_step)
    model = args.model
    history = []
    last_agent = direct_agent

    SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    name = direct_agent.name if direct_agent else "manager"
    transcript = SESSIONS_DIR / f"{datetime.now():%Y-%m-%d_%H-%M}_{name}.md"
    print(f"Chatting with {name}. /exit to quit.\n")

    while True:
        try:
            message = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not message:
            continue
        if message == "/exit":
            break
        if message.startswith("/model"):
            parts = message.split()
            model = None if len(parts) < 2 or parts[1] == "auto" else parts[1]
            print(f"model: {model or 'auto routing'}\n")
            continue
        if message.startswith("/lesson"):
            lesson = message[len("/lesson"):].strip()
            if lesson and last_agent:
                last_agent.add_lessons([lesson])
                print(f"  lesson saved to agents/lessons/{last_agent.name}.md\n")
            else:
                print("  no agent has answered yet\n")
            continue

        if direct_agent:
            reply = direct_agent.ask(message, history, model=model)
            ok, text, speaker, used = reply.ok, reply.text, direct_agent.name, reply.model_key
            print(f"  > {direct_agent.name:<11} {'direct':<24} {used or '-':<22} {reply.duration:>5.1f}s")
        else:
            turn = orchestrator.handle(message, history, model=model)
            ok, text, speaker, used, reply = turn.ok, turn.text, turn.lead, turn.model_key, turn.reply
            if turn.lead in orchestrator.agents:
                last_agent = orchestrator.agents[turn.lead]

        if not ok:
            print("All models failed. Try again or switch with /model.\n")
            continue

        print(f"\n[{speaker} | {used}]")
        print(text)
        print_saved(reply)
        print()

        history.append({"user": message, "agent": text})
        with transcript.open("a", encoding="utf-8") as f:
            f.write(f"**Ron:** {message}\n\n**{speaker} ({used}):** {text}\n\n")


if __name__ == "__main__":
    main()
