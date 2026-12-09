"""
Bridge between the desktop UI and the engine. No UI code here, so it can be tested without a window.

The UI calls send(); work runs in a background thread; progress and results are pushed through `emit`,
a callable that receives (event_name, payload_dict). In the app, emit forwards to JavaScript.
"""

import os
import threading
import time
import traceback
import webbrowser
from datetime import datetime
from pathlib import Path

from engine import quota
from engine.memory import MEMORY_DIR
from engine.orchestrator import Orchestrator
from engine.router import Router

ROOT = Path(__file__).resolve().parent.parent
SESSIONS_DIR = ROOT / "logs" / "sessions"
MANAGER = "manager"
DRAFT_INTERVAL_SECONDS = 0.15
MAX_LOG_MESSAGES = 200


class Backend:
    def __init__(self, emit):
        self.emit = emit
        self.router = Router()
        self.orchestrator = Orchestrator(self.router, on_event=self._on_step, on_draft=self._on_draft)
        self._last_draft = 0.0
        self.history = {}
        self.busy = False
        self.last_agent = None
        self._lock = threading.Lock()
        self._log = []
        SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
        self.transcript = SESSIONS_DIR / f"{datetime.now():%Y-%m-%d_%H-%M}_app.md"

    # ---------- called by the UI ----------

    def state(self):
        agents = list(self.orchestrator.agents)
        return {
            "agents": agents,
            "targets": [MANAGER] + agents,
            "models": ["auto"] + list(self.router.models),
            "agent_models": {name: self.router.chain_for(self.router.agent_task(name))[0] for name in agents},
            "busy": self.busy,
            "claude_usage_url": quota.CLAUDE_USAGE_URL,
        }

    def send(self, text, target=MANAGER, model="auto"):
        text = (text or "").strip()
        if not text:
            return {"accepted": False, "reason": "empty"}

        if text.startswith("/lesson"):
            return self._lesson(text[len("/lesson"):].strip(), target)

        with self._lock:
            if self.busy:
                return {"accepted": False, "reason": "busy"}
            self.busy = True

        user_message = {"kind": "user", "text": text, "target": target}
        self._record(dict(user_message))
        self.emit("user_message", user_message)

        model = None if model in (None, "", "auto") else model
        thread = threading.Thread(target=self._run, args=(text, target, model), daemon=True)
        thread.start()
        return {"accepted": True}

    def messages(self):
        """Chat so far, so a device that connects mid-session sees the same conversation."""
        with self._lock:
            return list(self._log)

    def _record(self, message):
        message["time"] = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            self._log.append(message)
            del self._log[:-MAX_LOG_MESSAGES]

    def open_url(self, url):
        if isinstance(url, str) and url.startswith(("https://", "http://")):
            webbrowser.open(url)
            return {"opened": True}
        return {"opened": False, "reason": "only http(s) links"}

    def quota(self):
        return quota.snapshot()

    def open_claude_usage(self):
        webbrowser.open(quota.CLAUDE_USAGE_URL)
        return {"opened": True}

    def open_memory(self):
        if hasattr(os, "startfile"):
            os.startfile(MEMORY_DIR)
            return {"opened": True}
        return {"opened": False, "reason": "not on Windows"}

    # ---------- internals ----------

    def _run(self, text, target, model):
        history = self.history.setdefault(target, [])
        try:
            self.emit("turn_started", {"target": target})
            if target == MANAGER:
                turn = self.orchestrator.handle(text, history, model=model)
                ok, answer, speaker, used, reply = turn.ok, turn.text, turn.lead, turn.model_key, turn.reply
                if turn.lead in self.orchestrator.agents:
                    self.last_agent = self.orchestrator.agents[turn.lead]
            elif target == "qa":
                turn = self.orchestrator.run_qa(text)
                ok, answer, speaker, used, reply = turn.ok, turn.text, "qa", turn.model_key, None
            else:
                agent = self.orchestrator.agents[target]
                self.emit("step", {"agent": agent.name, "role": "direct", "model": None,
                                   "duration": 0, "ok": True, "note": "", "phase": "start"})
                reply = agent.ask(text, history, model=model,
                                  on_answer_text=lambda t, name=agent.name: self._on_draft(name, t))
                ok, answer, speaker, used = reply.ok, reply.text, agent.name, reply.model_key
                self.emit("step", {"agent": agent.name, "role": "direct", "model": used,
                                   "duration": round(reply.duration, 1), "ok": ok, "note": "", "phase": "done"})
                self.last_agent = agent

            if not ok:
                self._error("כל המודלים נכשלו. נסה שוב או בחר מודל אחר.")
                return

            history.append({"user": text, "agent": answer})
            payload = {
                "speaker": speaker,
                "model": used,
                "text": answer,
                "saved_ideas": [p.name for p in getattr(reply, "saved_files", [])] if reply else [],
                "decisions": list(getattr(reply, "saved_decisions", [])) if reply else [],
                "lessons": list(getattr(reply, "saved_lessons", [])) if reply else [],
                "warning": getattr(reply, "warning", "") if reply else "",
            }
            self._record({"kind": "answer", **payload})
            self.emit("answer", payload)
            with self.transcript.open("a", encoding="utf-8") as f:
                f.write(f"**Ron:** {text}\n\n**{speaker} ({used}):** {answer}\n\n")
        except Exception as exc:
            traceback.print_exc()
            self._error(f"שגיאה פנימית: {exc}")
        finally:
            self.busy = False
            self.emit("turn_finished", {})

    def _error(self, message):
        self._record({"kind": "error", "message": message})
        self.emit("error", {"message": message})

    def _on_draft(self, agent_name, text):
        now = time.time()
        if now - self._last_draft < DRAFT_INTERVAL_SECONDS:
            return
        self._last_draft = now
        self.emit("draft", {"agent": agent_name, "text": text})

    def _on_step(self, step):
        self.emit("step", {
            "agent": step.agent,
            "role": step.role,
            "model": step.model_key,
            "duration": round(step.duration, 1),
            "ok": step.ok,
            "note": step.note,
            "phase": step.phase,
        })

    def _lesson(self, lesson, target):
        agent = self.orchestrator.agents.get(target) if target != MANAGER else self.last_agent
        if not lesson or agent is None:
            return {"accepted": False, "reason": "no agent to attach the lesson to yet"}
        agent.add_lessons([lesson])
        self._record({"kind": "lesson", "agent": agent.name, "lesson": lesson})
        self.emit("lesson_saved", {"agent": agent.name, "lesson": lesson})
        return {"accepted": True, "lesson": True}
