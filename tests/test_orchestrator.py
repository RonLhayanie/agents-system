"""
Step 4 check: the manager routes, the lead consults, the critic reviews, limits hold.
Runs with commit=False so the test never writes to Ron's memory or lessons.
The lead runs on claude-sonnet to save Opus quota; the critic and researcher use normal routing.

    python tests\test_orchestrator.py
"""

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))

import re
import sys

from engine import memory
from engine.orchestrator import Orchestrator
from engine.router import Router

HEBREW = re.compile(r"[֐-׿]")
DIRECT_MESSAGE = "מה זה MVP? תענה במשפט אחד."
IDEA_MESSAGE = (
    "זה רעיון לבדיקה של המערכת: בוט וואטסאפ שעונה ללקוחות של מספרות קטנות בישראל וקובע להן תורים. "
    "תעריך אותו. אני רוצה לדעת מי המתחרים בישראל ומה הם גובים."
)


def show(step):
    if step.phase == "start":
        return
    note = f"  ({step.note})" if step.note else ""
    print(f"  > {step.agent:<11} {step.role:<24} {step.model_key or '-':<22} {step.duration:>5.1f}s "
          f"{'ok' if step.ok else 'FAILED'}{note}")


def report(name, passed, detail=""):
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))
    return passed


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    router = Router()
    orch = Orchestrator(router, on_event=show)
    results = []

    print("\n--- direct question ---")
    turn = orch.handle(DIRECT_MESSAGE, [], commit=False)
    results.append(report("routed to a direct answer", turn.ok and turn.lead == "assistant", turn.lead))
    results.append(report("direct answer in Hebrew", bool(HEBREW.search(turn.text)), turn.text[:120]))

    print("\n--- idea evaluation (lead forced to claude-sonnet) ---")
    before = {p.name for p in memory.IDEAS_DIR.glob("*.md")}
    turn = orch.handle(IDEA_MESSAGE, [], model="claude-sonnet", commit=False)
    agents_used = {s.agent for s in turn.steps if s.agent not in ("manager", "assistant")}

    results.append(report("routed to strategist", turn.lead == "strategist", turn.lead))
    results.append(report("final answer in Hebrew", turn.ok and bool(HEBREW.search(turn.text))))
    results.append(report("critic reviewed", any(s.agent == "critic" and s.role == "review" for s in turn.steps)))
    results.append(report("round limit held", turn.rounds <= orch.max_rounds, f"{turn.rounds}/{orch.max_rounds}"))
    results.append(report("agent limit held", len(agents_used) <= orch.max_agents, ", ".join(sorted(agents_used))))
    consulted = [s for s in turn.steps if s.role.startswith("consulted")]
    print(f"[INFO] consultations: {len(consulted)} " + ", ".join(s.agent for s in consulted))

    print(f"\n{turn.text}\n")

    for path in memory.IDEAS_DIR.glob("*.md"):
        if path.name not in before:
            path.unlink()
            print(f"  cleaned up memory/ideas/{path.name}")

    total = sum(s.duration for s in turn.steps)
    print("\n" + "=" * 50)
    print(f"{sum(results)}/{len(results)} passed. Idea evaluation took {total:.0f}s across {len(turn.steps)} steps.")


if __name__ == "__main__":
    main()
