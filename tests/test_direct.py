"""
Tests direct conversations with one agent in engine.app_backend, with a fake orchestrator (no model calls).

    python tests\test_direct.py
"""

import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine import app_backend, conversations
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


def make_backend(store_dir=None):
    events = []
    backend = Backend.__new__(Backend)
    backend.emit = lambda name, payload: events.append((name, payload))
    backend.orchestrator = FakeOrchestrator()
    backend._last_draft = 0.0
    backend.store = conversations.Store(store_dir or Path(tempfile.mkdtemp()))
    backend.busy = False
    backend.last_agent = None
    backend._lock = threading.Lock()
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


def saved_tests():
    folder = Path(tempfile.mkdtemp())
    b, events = make_backend(folder)
    run(b, "first topic", target=MANAGER)
    run(b, "a question for the critic", target="critic")

    again, _ = make_backend(folder)  # the server restarted
    check("conversations survive a restart", [m["text"] for m in again.messages("general", MANAGER)
                                              if m["kind"] == "user"] == ["first topic"])
    check("the agents' context survives a restart", len(again.store.history("general", "critic")) == 1)

    code, _ = again.new_conversation("general", MANAGER)
    check("new conversation starts empty", code == 200 and again.messages("general", MANAGER) == []
          and again.store.history("general", MANAGER) == [])
    listed = again.conversations_call("list", {"thread": "general", "target": MANAGER})[1]["conversations"]
    check("the earlier conversation is kept in the list, with a title",
          len(listed) == 1 and listed[0]["title"] == "first topic" and not listed[0]["current"])
    check("other places keep their own conversation", len(again.messages("general", "critic")) == 2)

    run(again, "second topic", target=MANAGER)
    code, opened = again.conversations_call("open", {"id": listed[0]["id"]})
    check("opening an earlier conversation brings it back",
          code == 200 and [m["text"] for m in opened["messages"] if m["kind"] == "user"] == ["first topic"])
    listed = again.conversations_call("list", {"thread": "general", "target": MANAGER})[1]["conversations"]
    check("both conversations are listed, the opened one is current",
          len(listed) == 2 and [c["current"] for c in listed if c["title"] == "first topic"] == [True])

    third, _ = make_backend(folder)
    check("the opened conversation stays current after a restart",
          [m["text"] for m in third.messages("general", MANAGER) if m["kind"] == "user"] == ["first topic"])

    second = [c for c in listed if c["title"] == "second topic"][0]
    third.conversations_call("delete", {"id": second["id"]})
    listed = third.conversations_call("list", {"thread": "general", "target": MANAGER})[1]["conversations"]
    check("delete removes only that conversation", [c["title"] for c in listed] == ["first topic"])
    check("bad ids are refused", third.conversations_call("open", {"id": "../../config/server"})[0] == 404)
    third.busy = True
    check("nothing changes while the team is answering", third.new_conversation("general", MANAGER)[0] == 409)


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
    note = b.store.history("general", MANAGER)[-1]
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
    b._record(old)
    check("old messages without a target belong to the team conversation",
          any(m.get("text") == "old" for m in b.messages("general", MANAGER)))

    drafts = [p for n, p in events if n in ("draft", "step", "turn_finished")]
    check("events carry the conversation they belong to", all("target" in p for p in drafts) or not drafts)

    saved_tests()

    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed.")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
