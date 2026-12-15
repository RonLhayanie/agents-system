"""
Bridge between the desktop UI and the engine. No UI code here, so it can be tested without a window.

The UI calls send(); work runs in a background thread; progress and results are pushed through `emit`,
a callable that receives (event_name, payload_dict). In the app, emit forwards to JavaScript.
"""

import os
import threading
import uuid
import time
import traceback
import webbrowser
from datetime import datetime
from pathlib import Path

from engine import actions, connectors, conversations, documents, profile, quota, settings
from engine.settings import tr
from engine.memory import MEMORY_DIR
from engine.orchestrator import Orchestrator
from engine.router import Router

ROOT = Path(__file__).resolve().parent.parent
SESSIONS_DIR = ROOT / "logs" / "sessions"
MANAGER = "manager"
DRAFT_INTERVAL_SECONDS = 0.15
GENERAL = "general"
NOTE_CHARS = 300  # how much of a direct conversation the manager sees, per exchange
MAX_ATTACHMENT_CHARS = 60_000  # per file; more than that is cut, and the agent is told so
MAX_ATTACHMENTS = 5
KEPT_UPLOADS = 30
HISTORY_FILE_CHARS = 6_000  # later turns see only the start of an attached file


class Backend:
    def __init__(self, emit):
        self.emit = emit
        self.router = Router()
        self.orchestrator = Orchestrator(self.router, on_event=self._on_step, on_draft=self._on_draft)
        self._last_draft = 0.0
        self.store = conversations.Store()
        self.busy = False
        self.last_agent = None
        self._lock = threading.Lock()
        self._deciding = set()
        self._thread = GENERAL
        self._target = MANAGER
        self._job_targets = {}
        self._uploads = {}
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
            "profile": profile.status(),
            "settings": settings.load(),
        }

    def upload(self, name, data_b64):
        """A file attached in the chat: its text is kept until the message that uses it is sent."""
        name = os.path.basename(str(name or "file")).strip()[:120] or "file"
        try:
            text = documents.read_upload(name, data_b64)
        except documents.DocumentError as exc:
            return 400, {"error": str(exc)}
        cut = len(text) > MAX_ATTACHMENT_CHARS
        upload_id = uuid.uuid4().hex[:12]
        with self._lock:
            self._uploads[upload_id] = {"name": name, "text": text[:MAX_ATTACHMENT_CHARS], "cut": cut}
            while len(self._uploads) > KEPT_UPLOADS:
                self._uploads.pop(next(iter(self._uploads)))
        return 200, {"id": upload_id, "name": name, "chars": min(len(text), MAX_ATTACHMENT_CHARS), "cut": cut}

    def _take_attachments(self, ids):
        files = []
        with self._lock:
            for upload_id in list(ids or [])[:MAX_ATTACHMENTS]:
                item = self._uploads.pop(str(upload_id), None)
                if item:
                    files.append(item)
        return files

    def send(self, text, target=MANAGER, model="auto", project=None, attachments=None):
        """project: the managed project Ron is focused on, or None for the general conversation.
        target: the manager, or one agent Ron talks to directly.
        Each (project, target) pair is its own conversation with its own history."""
        text = (text or "").strip()
        target = target or MANAGER
        if attachments and not isinstance(attachments, list):
            return {"accepted": False, "reason": "bad attachments"}
        if not text and not attachments:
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

        files = self._take_attachments(attachments)
        if attachments and not files:
            self.busy = False
            return {"accepted": False, "reason": "attachments expired"}
        if not text:
            text = (tr("תקרא את הקובץ המצורף ותגיד לי מה אתה חושב.", "Read the attached file and tell me what you think.")
                    if len(files) == 1 else
                    tr("תקרא את הקבצים המצורפים ותגיד לי מה אתה חושב.", "Read the attached files and tell me what you think."))
        full_text = text + "".join(_file_block(f, None) for f in files)
        history_text = text + "".join(_file_block(f, HISTORY_FILE_CHARS) for f in files)
        user_message = {"kind": "user", "text": text, "target": target, "thread": thread,
                        "attachments": [{"name": f["name"], "chars": len(f["text"])} for f in files]}
        self._record(dict(user_message))
        self.emit("user_message", user_message)

        model = None if model in (None, "", "auto") else model
        worker = threading.Thread(target=self._run, args=(full_text, target, model, thread, history_text),
                                  daemon=True)
        worker.start()
        return {"accepted": True}

    def messages(self, thread=None, target=None):
        """The current conversation of one place, so every device and every restart shows the same."""
        found = self.store.messages(thread or GENERAL, target or MANAGER)
        for m in found:
            if m.get("actions"):
                m["actions"] = [actions.get(a["id"]) or a for a in m["actions"]]
        return found

    def _history(self, thread, target):
        return self.store.history(thread, target)

    def new_conversation(self, thread, target):
        """Keeps this conversation in the list of earlier ones and starts an empty one. The agents' short-term
        context starts over; long-term memory (profile, decisions, ideas, lessons) stays."""
        thread = thread or GENERAL
        target = target or MANAGER
        if self.busy:
            return 409, {"error": tr("רגע, הצוות עוד עונה. אפשר להתחיל שיחה חדשה כשהתשובה תסתיים.",
                                     "The team is still answering. Start a new conversation when it finishes.")}
        self.store.start_new(thread, target)
        if target == MANAGER:
            self.last_agent = None
        self.emit("conversation_cleared", {"thread": thread, "target": target})
        return 200, {"ok": True}

    def conversations_call(self, action, data):
        """list {thread, target} | open {id} | delete {id}"""
        if action == "list":
            thread, target = str(data.get("thread") or GENERAL), str(data.get("target") or MANAGER)
            return 200, {"conversations": self.store.list(thread, target)}
        if self.busy:
            return 409, {"error": tr("רגע, הצוות עוד עונה.", "The team is still answering.")}
        if action == "open":
            conv = self.store.open(str(data.get("id", "")))
            if conv is None:
                return 404, {"error": tr("השיחה לא נמצאה.", "Conversation not found.")}
            if conv["target"] == MANAGER:
                self.last_agent = None
            self.emit("conversation_cleared", {"thread": conv["thread"], "target": conv["target"], "reload": True})
            return 200, {"thread": conv["thread"], "target": conv["target"], "messages": self.messages(conv["thread"], conv["target"])}
        if action == "delete":
            conv = self.store.delete(str(data.get("id", "")))
            if conv is None:
                return 404, {"error": tr("השיחה לא נמצאה.", "Conversation not found.")}
            self.emit("conversation_cleared", {"thread": conv["thread"], "target": conv["target"], "reload": True})
            return 200, {"ok": True}
        return 404, {"error": "unknown action"}

    def _record(self, message):
        message["time"] = datetime.now().isoformat(timespec="seconds")
        self.store.add_message(message, message.get("thread", GENERAL), message.get("target", MANAGER))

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

    def _run(self, text, target, model, thread=GENERAL, history_text=None):
        history = self._history(thread, target)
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
                    names = ", ".join(sorted(self._project_names())) or tr(
                        "(אין פרויקטים ב-config/projects.yaml)", "(no projects in config/projects.yaml)")
                    self._error(tr("לא מצאתי בהודעה שם של פרויקט רשום. הפרויקטים: ",
                                   "No registered project name in the message. Projects: ") + names, thread)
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
                self._error(self._failure_message(), thread)
                return

            history.append({"user": history_text or text, "agent": answer})
            self.store.save(thread, target)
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
                "profile_facts": list(getattr(reply, "profile_facts", [])) if reply else [],
                "warning": getattr(reply, "warning", "") if reply else "",
                "approval": approval,
                "actions": actions.propose(speaker, reply.proposed_actions, thread, target)
                if reply and getattr(reply, "proposed_actions", None) else [],
                "thread": thread,
                "target": target,
            }
            self._record({"kind": "answer", **payload})
            self.emit("answer", payload)
            with self.transcript.open("a", encoding="utf-8") as f:
                f.write(f"**Ron:** {text}\n\n**{speaker} ({used}):** {answer}\n\n")
        except Exception as exc:
            traceback.print_exc()
            self._error(tr("שגיאה פנימית: ", "Internal error: ") + str(exc), thread)
        finally:
            self.busy = False
            self.emit("turn_finished", {"thread": thread, "target": target})

    def _note_for_manager(self, thread, agent, text, answer):
        """A direct conversation stays between Ron and the agent, but the manager gets a short note of it,
        so after switching back he knows what was agreed."""
        manager_history = self._history(thread, MANAGER)
        manager_history.append({
            "user": f"[Ron talked directly to the {agent} agent] {_clip(text)}",
            "agent": f"[{agent} answered] {_clip(answer)}",
        })
        self.store.save(thread, MANAGER)

    # ---------- settings ----------

    def save_settings(self, changes):
        try:
            data = settings.save(changes)
        except settings.SettingsError as exc:
            return 400, {"error": str(exc)}
        self.emit("settings", data)
        return 200, data

    # ---------- connectors ----------

    def connectors_call(self, action, data):
        try:
            if action == "get":
                return 200, connectors.state()
            if action == "refresh":
                return 200, connectors.discover()
            if action == "grant":
                name, agent, allowed = str(data.get("name", "")), str(data.get("agent", "")), bool(data.get("allowed"))
                result = connectors.set_grant(name, agent, allowed)
                actions.log("granted" if allowed else "revoked", connector=name, agent=agent)
                return 200, result
        except connectors.ConnectorError as exc:
            return 400, {"error": str(exc)}
        return 404, {"error": "not found"}

    # ---------- actions in Ron's apps (approve / cancel, log) ----------

    def action_decide(self, action_id, approve):
        """Ron's Approve / Cancel on an action card. Approving runs it in the background."""
        try:
            if not approve:
                action = actions.cancel(str(action_id))
                self._action_event(action)
                return 200, action
            action = actions.start(str(action_id))
        except actions.ActionError as exc:
            return 409, {"error": str(exc)}
        self._action_event(action)
        threading.Thread(target=self._execute_action, args=(action["id"],), daemon=True).start()
        return 200, action

    def _execute_action(self, action_id):
        action = actions.execute(self.router, action_id)
        history = self._history(action["thread"], action["target"])
        history.append({"user": f"[Ron answered your proposed action: {action['tool']} in {action['connector']}]",
                        "agent": f"[Result: {action['status']}] {action['result']}"})
        self.store.save(action["thread"], action["target"])
        self._action_event(action)

    def _action_event(self, action):
        self.emit("action", action)

    def action_log(self):
        return {"entries": actions.recent()}

    # ---------- owner profile (onboarding) ----------

    def profile_call(self, action, data):
        """One entry point for the profile screen. Returns (status_code, body)."""
        try:
            if action == "get":
                return 200, profile.get()
            if action == "answers":
                return 200, profile.save_answers(data.get("answers"))
            if action == "document":
                return 200, profile.read_document(str(data.get("name", "")), str(data.get("data", "")))
            if action == "compose":
                return 200, profile.compose(self.router)
            if action == "save":
                return 200, profile.save_profile(str(data.get("markdown", "")))
            if action == "add":
                return 200, profile.add_fact(str(data.get("fact", "")))
            if action == "skip":
                return 200, profile.skip()
        except profile.ProfileError as exc:
            return 400, {"error": str(exc)}
        return 404, {"error": "not found"}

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
                message = tr(f"אושר ומוזג ל-main. {job.get('project')} יעלה לפרודקשן בדקות הקרובות.",
                             f"Approved and merged to main. {job.get('project')} will go to production in a few minutes.")
            else:
                message = tr("נדחה. ה-pull request נסגר והבראנץ' נמחק. שום דבר לא עלה לפרודקשן.",
                             "Rejected. The pull request was closed and the branch deleted. Nothing went to production.")
            payload = {"job_id": job_id, "status": job["status"], "message": message,
                       "thread": job.get("project", GENERAL), "target": self._job_targets.get(job_id, MANAGER)}
        except Exception as exc:
            thread = GENERAL
            try:
                thread = builder.load_job(job_id)[0].get("project", GENERAL)
            except Exception:
                pass
            payload = {"job_id": job_id, "status": "error", "message": tr("הפעולה נכשלה: ", "The action failed: ") + str(exc), "thread": thread,
                       "target": self._job_targets.get(job_id, MANAGER)}
        finally:
            with self._lock:
                self._deciding.discard(job_id)
        actions.log("builder_" + ("approved" if approve else "rejected"), job_id=job_id, status=payload["status"],
                    result=payload["message"][:500])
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

    def _failure_message(self):
        """What went wrong in plain words, and what Ron can do about it."""
        attempts = getattr(self.router, "last_failure", None) or []
        self.router.last_failure = []
        errors = " ".join(a.error.lower() for a in attempts)
        if attempts and all(a.quota_exhausted for a in attempts):
            return tr("נגמרה המכסה במודלים שהמשימה הזאת צריכה. אפשר לחכות שהמכסה תתחדש (רואים מתי בתפריט > מכסה), "
                      "או לבחור מודל אחר למעלה.",
                      "The models this task needs are out of quota. Wait for it to reset (Menu > Quota), "
                      "or pick another model at the top.")
        if "timed out" in errors or "timeout" in errors:
            return tr("המודל לא סיים בזמן. נסה שוב, או חלק את הבקשה לחלקים קטנים יותר.",
                      "The model did not finish in time. Try again, or split the request into smaller parts.")
        if "not found" in errors and ("claude" in errors or "agy" in errors):
            return tr("לא מצאתי את Claude או את Antigravity במחשב. בדוק שהם מותקנים ושהשרת הופעל מחדש.",
                      "Claude or Antigravity was not found on the computer. Check they are installed, then restart the server.")
        if "auth" in errors or "login" in errors or "log in" in errors:
            return tr("צריך להתחבר מחדש ל-Claude או ל-Google. הרץ את claude פעם אחת בחלון רגיל ותתחבר.",
                      "Claude or Google needs you to sign in again. Run claude once in a terminal and sign in.")
        return tr("הסוכן לא הצליח לענות הפעם. נסה שוב בעוד רגע. אם זה חוזר, שלח לי את השורה האחרונה ב-logs\\runs.jsonl.",
                  "The agent could not answer this time. Try again in a moment. If it keeps happening, check the last line of logs\\runs.jsonl.")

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


def _file_block(f, limit):
    body = f["text"] if limit is None or len(f["text"]) <= limit else (
        f["text"][:limit] + "\n[... the rest of the file was shown in full earlier; Ron can attach it again]")
    note = " (cut, only the first part)" if f["cut"] else ""
    return f"\n\n--- Attached file: {f['name']}{note} ---\n{body}\n--- End of {f['name']} ---"
