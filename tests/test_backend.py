"""
Step 5 backend check, no window: events stream correctly, are JSON-safe, busy state is enforced.
Uses only cheap models (Hydrogen). Does not write to memory or lessons.

    python tests\test_backend.py
"""

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))

import json
import re
import sys
import threading

from engine.app_backend import Backend

HEBREW = re.compile(r"[֐-׿]")
TIMEOUT = 240


class Recorder:
    def __init__(self):
        self.events = []
        self.done = threading.Event()

    def __call__(self, name, payload):
        json.dumps(payload, ensure_ascii=False)  # raises if not JSON-safe
        self.events.append((name, payload))
        if name == "turn_finished":
            self.done.set()

    def reset(self):
        self.events.clear()
        self.done.clear()

    def names(self):
        return [name for name, _ in self.events]

    def first(self, name):
        return next((p for n, p in self.events if n == name), None)


def report(name, passed, detail=""):
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))
    return passed


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    rec = Recorder()
    backend = Backend(rec)
    results = []

    state = backend.state()
    results.append(report("state lists agents and manager", "manager" in state["targets"] and len(state["agents"]) >= 4,
                          ", ".join(state["targets"])))

    results.append(report("empty message rejected", backend.send("   ")["accepted"] is False))
    results.append(report("lesson without an agent rejected", backend.send("/lesson test")["accepted"] is False))

    print("\n--- manager, direct question ---")
    accepted = backend.send("מה זה API? תענה במשפט אחד.", "manager", "auto")["accepted"]
    busy_second = backend.send("עוד הודעה", "manager", "auto")
    results.append(report("first message accepted", accepted))
    results.append(report("second message rejected while busy", busy_second.get("reason") == "busy"))
    finished = rec.done.wait(TIMEOUT)
    results.append(report("turn finished", finished))

    names = rec.names()
    answer = rec.first("answer") or {}
    starts = [p for n, p in rec.events if n == "step" and p["phase"] == "start"]
    dones = [p for n, p in rec.events if n == "step" and p["phase"] == "done"]
    print(f"  events: {names}")
    results.append(report("start and done step events", len(starts) >= 2 and len(dones) >= 2,
                          f"{len(starts)} start, {len(dones)} done"))
    results.append(report("answer in Hebrew", bool(HEBREW.search(answer.get("text", ""))), answer.get("text", "")[:120]))
    results.append(report("event order", names[0] == "turn_started" and names[-1] == "turn_finished"))
    results.append(report("not busy after turn", backend.busy is False))

    print("\n--- direct to researcher on gemini-fast ---")
    rec.reset()
    backend.send("Name one popular Israeli booking app for barbershops. One line.", "researcher", "gemini-fast")
    finished = rec.done.wait(TIMEOUT)
    answer = rec.first("answer") or {}
    results.append(report("direct agent turn finished with an answer", finished and bool(answer.get("text")),
                          f"{answer.get('speaker')} / {answer.get('model')}"))

    print("\n" + "=" * 50)
    print(f"{sum(results)}/{len(results)} passed")


if __name__ == "__main__":
    main()
