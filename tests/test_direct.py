"""
Tests direct conversations with one agent in engine.app_backend, with a fake orchestrator (no model calls).

    python tests\test_direct.py
"""

import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine import app_backend
from engine.app_backend import MANAGER, Backend
from engine.orchestrator import TurnResult

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))


class FakeReply:
    def __init__(self, text):
        self.ok, self.text, self.model_key, self.duration = True, text, "claude-sonnet", 0.1


class FakeAgent:
    def __init__(self, name):
        self.name = name
        self.seen = []

    def ask(self, text, history, model=None, extra_context="", on_answer_text=None):
        self.seen.append((text, list(history)))
        return FakeReply(f"{self.name} answers: {text}")


class FakeOrchestrator:
    def __init__(self):
        self.agents = {n: FakeAgent(n) for n in ("strategist", "critic", "researcher", "builder", "qa")}
        self.manager_saw = []
        self.builds = []
        self.intent = None

    def project_note(self, project):
        return ""

    def handle(self, text, history, model=None, project=None):
        self.manager_saw.append(list(history))
        return TurnResult(True, "manager answer", "assistant", "gemini-fast", [], 1)

    def build_intent(self, text, history, project=None):
        return self.intent

    def run_build(self, text, steps=None, project_id=None):
        self.builds.append((text, project_id))
        if project_id is None:
            return None
        return TurnResult(True, "built", "builder", "claude-sonnet", [], 1,
                          approval={"job_id": "job-1", "project": project_id})

    def run_qa(self, text, steps=None, project=None):
        return TurnResult(True, "qa report", "qa", "claude-opus", [], 1)


def make_backend():
    events = []
    backend = Backend.__new__(Backend)
    backend.emit = lambda name, payload: events.append((name, payload))
    backend.orchestrator = FakeOrchestrator()
    backend._last_draft = 0.0
    backend.history = {}
    backend.busy = False
    backend.last_agent = None
    backend._lock = threading.Lock()
    backend._log = []
    backend._deciding = set()
    backend._thread = app_backend.GENERAL
    backend._target = MANAGER
    backend._job_targets = {}
    backend.transcript = Path(tempfile.mkdtemp()) / "t.md"
    backend._project_names = lambda: ["coach-app"]
    return backend, events


def run(backend, text, target=MANAGER, project=None):
    backend._record({"kind": "user", "text": text, "target": target, "thread": project or "general"})
    backend._run(text, target, None, project or "general")


def main():
    b, events = make_backend()

    check("unknown agent refused", b.send("hi", target="nobody")["reason"] == "unknown agent")

    run(b, "how do we price this?", target="strategist")
    answer = [p for n, p in events if n == "answer"][-1]
    check("direct answer comes from the agent", answer["speaker"] == "strategist" and answer["target"] == "strategist")
    check("direct conversation has its own messages",
          len(b.messages("general", "strategist")) == 2 and b.messages("general", MANAGER) == [])

    run(b, "what did we agree?", target=MANAGER)
    saw = b.orchestrator.manager_saw[-1]
    check("manager gets a short note of the direct conversation",
          len(saw) == 1 and "strategist" in saw[0]["user"] and "how do we price" in saw[0]["user"])

    long_text = "x" * 2000
    run(b, long_text, target="critic")
    note = b.history[("general", MANAGER)][-1]
    check("the note is short, not the whole conversation", len(note["user"]) < 400 and len(note["agent"]) < 400)

    b.orchestrator.intent = None
    run(b, "how would you build the next feature?", target="builder", project="coach-app")
    check("a question to the builder gets an answer, not a build job",
          b.orchestrator.builds == [] and "builder answers" in b.messages("coach-app", "builder")[-1]["text"])

    b.orchestrator.intent = "coach-app"
    run(b, "add titles to the four cards", target="builder", project="coach-app")
    last = b.messages("coach-app", "builder")[-1]
    check("a change request to the builder starts a build",
          b.orchestrator.builds == [("add titles to the four cards", "coach-app")] and last["approval"]["job_id"] == "job-1")
    check("the approval remembers which conversation it belongs to", b._job_targets.get("job-1") == "builder")

    run(b, "/build fix the header", target=MANAGER, project="coach-app")
    check("/build still builds from the team conversation", b.orchestrator.builds[-1][0] == "/build fix the header")

    old = {"kind": "answer", "speaker": "assistant", "text": "old", "thread": "general"}
    b._log.append(old)
    check("old messages without a target belong to the team conversation", old in b.messages("general", MANAGER))

    drafts = [p for n, p in events if n in ("draft", "step", "turn_finished")]
    check("events carry the conversation they belong to", all("target" in p for p in drafts) or not drafts)

    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed.")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
