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
MAX_LOG_MESSAGES = 600
GENERAL = "general"
NOTE_CHARS = 300  # how much of a direct conversation the manager sees, per exchange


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
        self._deciding = set()
        self._thread = GENERAL
        self._target = MANAGER
        self._job_targets = {}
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
            "pending_jobs": self.pending_jobs(),
            "projects": self.projects(),
        }

    def send(self, text, target=MANAGER, model="auto", project=None):
        """project: the managed project Ron is focused on, or None for the general conversation.
        target: the manager, or one agent Ron talks to directly.
        Each (project, target) pair is its own conversation with its own history."""
        text = (text or "").strip()
        target = target or MANAGER
        if not text:
            return {"accepted": False, "reason": "empty"}
        if project and project not in self._project_names():
            return {"accepted": False, "reason": "unknown project"}
        if target != MANAGER and target not in self.orchestrator.agents:
            return {"accepted": False, "reason": "unknown agent"}
        thread = project or GENERAL

        if text.startswith("/lesson"):
            return self._lesson(text[len("/lesson"):].strip(), target, thread)

        with self._lock:
            if self.busy:
                return {"accepted": False, "reason": "busy"}
            self.busy = True

        user_message = {"kind": "user", "text": text, "target": target, "thread": thread}
        self._record(dict(user_message))
        self.emit("user_message", user_message)

        model = None if model in (None, "", "auto") else model
        worker = threading.Thread(target=self._run, args=(text, target, model, thread), daemon=True)
        worker.start()
        return {"accepted": True}

    def messages(self, thread=None, target=None):
        """One conversation so far, so a device that connects mid-session sees the same conversation."""
        thread = thread or GENERAL
        target = target or MANAGER
        with self._lock:
            return [m for m in self._log
                    if m.get("thread", GENERAL) == thread and m.get("target", MANAGER) == target]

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

    def _run(self, text, target, model, thread=GENERAL):
        history = self.history.setdefault((thread, target), [])
        project = None if thread == GENERAL else thread
        self._thread = thread
        self._target = target
        approval = None
        try:
            self.emit("turn_started", {"target": target, "thread": thread})
            build_turn = None
            if text.startswith("/build"):
                build_turn = self.orchestrator.run_build(text, project_id=project)
                if build_turn is None:
                    names = ", ".join(sorted(self._project_names())) or "(אין פרויקטים ב-config/projects.yaml)"
                    self._error(f"לא מצאתי בהודעה שם של פרויקט רשום. הפרויקטים: {names}", thread)
                    return
            elif target == "builder":
                build_project = self.orchestrator.build_intent(text, history, project)
                if build_project:
                    build_turn = self.orchestrator.run_build(text, project_id=build_project)
            if build_turn is not None:
                turn = build_turn
                ok, answer, speaker, used, reply = turn.ok, turn.text, "builder", turn.model_key, None
                approval = turn.approval
            elif target == MANAGER:
                turn = self.orchestrator.handle(text, history, model=model, project=project)
                ok, answer, speaker, used, reply = turn.ok, turn.text, turn.lead, turn.model_key, turn.reply
                approval = turn.approval
                if turn.lead in self.orchestrator.agents:
                    self.last_agent = self.orchestrator.agents[turn.lead]
            elif target == "qa":
                turn = self.orchestrator.run_qa(text, project=project)
                ok, answer, speaker, used, reply = turn.ok, turn.text, "qa", turn.model_key, None
            else:
                agent = self.orchestrator.agents[target]
                self.emit("step", {"agent": agent.name, "role": "direct", "model": None,
                                   "duration": 0, "ok": True, "note": "", "phase": "start", "thread": thread,
                                   "target": target})
                reply = agent.ask(text, history, model=model, extra_context=self.orchestrator.project_note(project),
                                  on_answer_text=lambda t, name=agent.name: self._on_draft(name, t))
                ok, answer, speaker, used = reply.ok, reply.text, agent.name, reply.model_key
                self.emit("step", {"agent": agent.name, "role": "direct", "model": used,
                                   "duration": round(reply.duration, 1), "ok": ok, "note": "", "phase": "done",
                                   "thread": thread, "target": target})
                self.last_agent = agent

            if not ok:
                self._error("כל המודלים נכשלו. נסה שוב או בחר מודל אחר.", thread)
                return

            history.append({"user": text, "agent": answer})
            if target != MANAGER:
                self._note_for_manager(thread, target, text, answer)
            if approval and approval.get("job_id"):
                self._job_targets[approval["job_id"]] = target
            payload = {
                "speaker": speaker,
                "model": used,
                "text": answer,
                "saved_ideas": [p.name for p in getattr(reply, "saved_files", [])] if reply else [],
                "decisions": list(getattr(reply, "saved_decisions", [])) if reply else [],
                "lessons": list(getattr(reply, "saved_lessons", [])) if reply else [],
                "warning": getattr(reply, "warning", "") if reply else "",
                "approval": approval,
                "thread": thread,
                "target": target,
            }
            self._record({"kind": "answer", **payload})
            self.emit("answer", payload)
            with self.transcript.open("a", encoding="utf-8") as f:
                f.write(f"**Ron:** {text}\n\n**{speaker} ({used}):** {answer}\n\n")
        except Exception as exc:
            traceback.print_exc()
            self._error(f"שגיאה פנימית: {exc}", thread)
        finally:
            self.busy = False
            self.emit("turn_finished", {"thread": thread, "target": target})

    def _note_for_manager(self, thread, agent, text, answer):
        """A direct conversation stays between Ron and the agent, but the manager gets a short note of it,
        so after switching back he knows what was agreed."""
        manager_history = self.history.setdefault((thread, MANAGER), [])
        manager_history.append({
            "user": f"[Ron talked directly to the {agent} agent] {_clip(text)}",
            "agent": f"[{agent} answered] {_clip(answer)}",
        })

    # ---------- builder approval ----------

    def pending_jobs(self):
        try:
            from engine import builder
            return [j["job_id"] for j in builder.pending_jobs()]
        except Exception:
            return []

    def decide(self, job_id, approve):
        """Ron's approve/reject button. Approving merges the pull request (production deploy for Vercel projects)."""
        with self._lock:
            if job_id in self._deciding:
                return {"accepted": False, "reason": "already in progress"}
            self._deciding.add(job_id)
        threading.Thread(target=self._decide, args=(job_id, bool(approve)), daemon=True).start()
        return {"accepted": True}

    def _decide(self, job_id, approve):
        from engine import builder
        try:
            job = builder.approve(job_id) if approve else builder.reject(job_id)
            if approve:
                message = f"אושר ומוזג ל-main. {job.get('project')} יעלה לפרודקשן בדקות הקרובות."
            else:
                message = "נדחה. ה-pull request נסגר והבראנץ' נמחק. שום דבר לא עלה לפרודקשן."
            payload = {"job_id": job_id, "status": job["status"], "message": message,
                       "thread": job.get("project", GENERAL), "target": self._job_targets.get(job_id, MANAGER)}
        except Exception as exc:
            thread = GENERAL
            try:
                thread = builder.load_job(job_id)[0].get("project", GENERAL)
            except Exception:
                pass
            payload = {"job_id": job_id, "status": "error", "message": f"הפעולה נכשלה: {exc}", "thread": thread,
                       "target": self._job_targets.get(job_id, MANAGER)}
        finally:
            with self._lock:
                self._deciding.discard(job_id)
        self._record({"kind": "decision", **payload})
        self.emit("decision", payload)

    def projects(self):
        """Managed projects for the side list: name, links, and the latest builder job of each."""
        try:
            from engine import builder
            projects = builder.load_projects()
            jobs = builder.all_jobs()
        except Exception:
            return []
        out = []
        for pid, cfg in projects.items():
            mine = [j for j in jobs if j.get("project") == pid]
            last = mine[-1] if mine else None
            out.append({
                "id": pid,
                "name": cfg.get("name", pid),
                "url": cfg.get("url", ""),
                "repo": cfg.get("repo", ""),
                "pending": sum(1 for j in mine if j.get("status") == "awaiting_approval"),
                "last": {k: last.get(k) for k in ("status", "task", "updated", "pr_url", "preview_url")} if last else None,
            })
        return out

    def _project_names(self):
        try:
            from engine import builder
            return list(builder.load_projects())
        except Exception:
            return []

    def _error(self, message, thread=GENERAL, target=None):
        target = target or self._target
        self._record({"kind": "error", "message": message, "thread": thread, "target": target})
        self.emit("error", {"message": message, "thread": thread, "target": target})

    def _on_draft(self, agent_name, text):
        now = time.time()
        if now - self._last_draft < DRAFT_INTERVAL_SECONDS:
            return
        self._last_draft = now
        self.emit("draft", {"agent": agent_name, "text": text, "thread": self._thread, "target": self._target})

    def _on_step(self, step):
        self.emit("step", {
            "agent": step.agent,
            "role": step.role,
            "model": step.model_key,
            "duration": round(step.duration, 1),
            "ok": step.ok,
            "note": step.note,
            "phase": step.phase,
            "thread": self._thread,
            "target": self._target,
        })

    def _lesson(self, lesson, target, thread=GENERAL):
        agent = self.orchestrator.agents.get(target) if target != MANAGER else self.last_agent
        if not lesson or agent is None:
            return {"accepted": False, "reason": "no agent to attach the lesson to yet"}
        agent.add_lessons([lesson])
        self._record({"kind": "lesson", "agent": agent.name, "lesson": lesson, "thread": thread, "target": target})
        self.emit("lesson_saved", {"agent": agent.name, "lesson": lesson, "thread": thread, "target": target})
        return {"accepted": True, "lesson": True}


def _clip(text):
    text = " ".join((text or "").split())
    return text if len(text) <= NOTE_CHARS else text[:NOTE_CHARS] + "..."
