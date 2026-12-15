"""
The manager. Routes Ron's message, runs the lead agent, handles consultations and critic review,
and saves memory once, from the final answer.

Flow (hard limits enforced here, not by the models):
    1. plan:    a cheap model picks direct answer or a lead agent, and whether a critic review is needed
    2. draft:   the lead answers; it may ask up to 2 other agents per round (one layer only: consultants cannot consult)
    3. consult: consultants answer in English; the lead writes a new draft with their input
    4. review:  for decisions, the critic reviews the final draft; if it does not hold, the lead revises once
    Total lead rounds <= limits.max_consult_rounds_per_task. Distinct agents <= limits.max_agents_per_task.
"""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date

from engine import connectors, settings
from engine.agent import PRINCIPLES_PATH, Agent

PLAN_HISTORY_TURNS = 3
LABELS = {"secretary": ("עוזר אישי", "personal assistant"),
          "strategist": ("יועץ עסקי", "business advisor"), "critic": ("מבקר", "critic"),
          "researcher": ("חוקר", "researcher"), "builder": ("בונה", "builder")}


def _label(name):
    he, en = LABELS.get(name, (name, name))
    return settings.tr(he, en)
SKIP_REVIEW_VERDICTS = {"no_go"}  # a NO-GO is not acted on, so it does not wait for a second Opus pass
REVIEW_TASKS = {"strategy", "pricing", "plan_build"}

PLAN_PROMPT = """\
You route messages in Ron's personal agent system. Ron writes in Hebrew.
Agents:
{agents}

Ron's managed projects (the builder can change their code):
{projects}

Return ONLY a JSON object, no other text:
{{"mode": "direct" | "agent" | "build", "lead": "<agent name or null>", "project": "<project id, only for build>",
  "review": true | false, "reason": "<short, English>",
  "answer": "<only when mode is direct: your full answer to Ron in natural Hebrew, short and direct; technical terms in English. Otherwise null>"}}

Rules:
- Ron's own apps come first: anything about his email, calendar, Drive, Docs, Sheets, Slides, Spotify,
  deployments or databases (reading them, or sending, replying, drafting, scheduling, creating, editing)
  -> "agent" with an agent that has access to that app (see "has access to" above), preferring the secretary
  for everyday tasks; the strategist only when the task is a business decision. Never "direct" for these,
  and never tell Ron it cannot be done: that agent can read the app and prepare the action for his approval.
  If no agent has access to that app, answer directly that Ron can give an agent access in
  Settings > Connections.
- "direct" for greetings, small talk, quick factual questions, definitions, simple lookups.
  In direct mode you answer Ron yourself in "answer" (follow the principles below). The answer is always in
  Hebrew, even when the message or the conversation contains English words.
- "agent" when the message needs an agent's expertise. Pick the single best lead.
  Business ideas, pricing, strategy, prioritization, whether to take a gig -> strategist.
  "Attack / stress-test / find holes in" something -> critic.
  Requests to research or find information, competitors, prices, sources -> researcher.
  Drafting an email or message for Ron, organizing his day, everyday personal tasks -> secretary.
  Software architecture, planning or writing code -> builder.
  Testing / checking / QA of one of Ron's apps, finding bugs in an app, reviewing how an app looks and works -> qa.
- "build" when Ron asks to change, fix, add or remove something in one of the managed projects above
  (a concrete change to the code or the app, not a question about it). Set "project" to its id.
  If he asks how to build something, or for a plan, or which project is meant is unclear -> "agent" with builder.
- "review": true when the answer is a business decision, an idea evaluation, a price, or a build plan,
  and the lead is not the critic. Otherwise false.

Principles for direct answers:
{principles}

Recent conversation:
{history}

Ron's message:
{message}"""

DIRECT_PROMPT = """\
You are the assistant in Ron's personal agent system. Today is {today}.
{principles}

Answer Ron's message directly, in natural fluent Hebrew, short and direct.
Technical terms, code and commands stay in English. No preamble.

Recent conversation:
{history}

Ron's message:
{message}"""

BUILD_INTENT_PROMPT = """\
Ron is talking directly to the builder agent of his personal agent system.
Decide whether his message asks for a concrete change to the code of one of his managed projects
(change, fix, add or remove something in the app) or is a question, a request for a plan, or a discussion.

Managed projects:
{projects}
{focus}
Recent conversation with the builder:
{history}

Ron's message:
{message}

Reply with JSON only:
{{"build": true or false, "project": "<project id, or null when unclear>"}}"""

REVIEW_QUESTION = """\
Review the {lead} agent's draft answer to Ron (shown above).
First line must be exactly one of: VERDICT: HOLDS / VERDICT: HOLDS WITH FIXES / VERDICT: DOES NOT HOLD
Then list only the issues that matter, each with the fix or the test. If it holds, say so in one line."""

REVISION_NOTE = """\
### Critic review of your draft
{review}

Revise your answer to address the critic's valid points.
Where you disagree with the critic, keep your position and say so openly in the answer,
showing Ron both views in one or two sentences. Do not hide the disagreement."""


@dataclass
class Step:
    agent: str
    role: str
    model_key: str
    duration: float
    ok: bool
    note: str = ""
    phase: str = "done"


@dataclass
class TurnResult:
    ok: bool
    text: str
    lead: str
    model_key: str
    steps: list = field(default_factory=list)
    rounds: int = 0
    reply: object = None
    approval: dict = None


class Orchestrator:
    def __init__(self, router, on_event=None, on_draft=None):
        self.router = router
        self.on_event = on_event or (lambda step: None)
        self.on_draft = on_draft  # on_draft(agent_name, text_so_far): live view of the lead's answer
        limits = router.limits
        self.max_rounds = int(limits.get("max_consult_rounds_per_task", 3))
        self.max_agents = int(limits.get("max_agents_per_task", 3))
        self.agents = {name: Agent(name, router) for name in router.agents if name != "manager"}

    def project_note(self, project):
        """Context line for agents when Ron is working inside one project's conversation."""
        if not project:
            return ""
        cfg = _managed_projects().get(project)
        if not cfg:
            return ""
        return (f"Ron is working on his project '{cfg.get('name', project)}' (id {project}, repo {cfg.get('repo', '?')}"
                + (f", live at {cfg['url']}" if cfg.get("url") else "")
                + "). Everything in this conversation is about that project unless he says otherwise.")

    def handle(self, message, history, model=None, commit=True, project=None):
        steps = []
        plan = self._plan(message, history, steps, project=project)

        if plan["mode"] == "direct":
            if plan.get("answer"):
                return TurnResult(True, plan["answer"], "assistant", steps[-1].model_key, steps, 1)
            return self._direct(message, history, steps)

        if plan["mode"] == "build":
            built = self.run_build(message, steps, project_id=plan.get("project") or project)
            if built is not None:
                return built

        if plan["lead"] == "qa":
            return self.run_qa(message, steps, project=project)

        lead = self.agents[plan["lead"]]
        review = plan["review"] and lead.name != "critic" and "critic" in self.agents
        draft_rounds = self.max_rounds - 1 if review else self.max_rounds

        involved = {lead.name}
        extra = self.project_note(project)
        rounds = 0
        reply = None

        while True:
            rounds += 1
            reserved = 1 if review and "critic" not in involved else 0
            room = self.max_agents - len(involved) - reserved
            can_consult = rounds < draft_rounds and room > 0
            options = [n for n in self.agents
                       if n not in involved and n != "qa" and not (reserved and n == "critic")] \
                if can_consult else None

            self._starting(lead.name, "lead" if rounds == 1 else "lead revision")
            reply = lead.ask(message, history, model=model, apply_memory=False,
                             extra_context=extra, consult_agents=options, on_answer_text=self._draft(lead.name))
            self._record(steps, Step(lead.name, "lead" if rounds == 1 else "lead revision",
                                     reply.model_key, reply.duration, reply.ok))
            if not reply.ok:
                return TurnResult(False, "", lead.name, "", steps, rounds)

            requests = reply.consult[:room] if can_consult else []
            if not requests:
                if can_consult and reply.consult_requested and rounds < draft_rounds:
                    # The lead asked only for agents it may not use, so its answer is a placeholder.
                    # Give it one more round without consultation to write the real answer.
                    extra += "\n(No consultation is available for that request. Write your complete final answer now.)\n"
                    rounds += 1
                    self._starting(lead.name, "lead revision")
                    reply = lead.ask(message, history, model=model, apply_memory=False, extra_context=extra,
                                     on_answer_text=self._draft(lead.name))
                    self._record(steps, Step(lead.name, "lead revision", reply.model_key, reply.duration, reply.ok))
                    if not reply.ok:
                        return TurnResult(False, "", lead.name, "", steps, rounds)
                break

            # Consultants work in parallel; results are added in request order.
            for req in requests:
                self._starting(req["agent"], f"consulted by {lead.name}", str(req["question"])[:120])
            with ThreadPoolExecutor(max_workers=len(requests)) as pool:
                futures = [
                    pool.submit(self.agents[req["agent"]].consult, lead.name, req["question"], message, reply.text)
                    for req in requests
                ]
                answers = [f.result() for f in futures]
            for req, answer in zip(requests, answers):
                self._record(steps, Step(req["agent"], f"consulted by {lead.name}",
                                         answer.model_key, answer.duration, answer.ok, str(req["question"])[:120]))
                involved.add(req["agent"])
                body = answer.text if answer.ok else "(consultant failed to answer)"
                extra += f"\n### {req['agent']} answered: {req['question']}\n{body}\n"

        verdict_now = (reply.assessment or {}).get("verdict")
        if review and verdict_now in SKIP_REVIEW_VERDICTS:
            self._record(steps, Step("critic", "review", "", 0.0, True, settings.tr("דולג: NO-GO", "skipped: NO-GO")))
            review = False

        if review and rounds < self.max_rounds:
            critic = self.agents["critic"]
            self._starting("critic", "review")
            critique = critic.consult(lead.name, REVIEW_QUESTION.format(lead=lead.name), message, draft=reply.text)
            verdict = _review_verdict(critique.text) if critique.ok else "unknown"
            self._record(steps, Step("critic", "review", critique.model_key, critique.duration, critique.ok, verdict))

            if critique.ok and verdict in ("holds_with_fixes", "does_not_hold"):
                rounds += 1
                extra += "\n" + REVISION_NOTE.format(review=critique.text)
                self._starting(lead.name, "final after review")
                revised = lead.ask(message, history, model=model, apply_memory=False, extra_context=extra,
                                   on_answer_text=self._draft(lead.name))
                self._record(steps, Step(lead.name, "final after review", revised.model_key, revised.duration, revised.ok))
                if revised.ok:
                    reply = revised

        if commit:
            lead.commit(reply)  # never raises: malformed memory entries are skipped
        return TurnResult(True, reply.text, lead.name, reply.model_key, steps, rounds, reply)

    # ---------- QA ----------

    def run_qa(self, message, steps=None, project=None):
        """Run the QA agent on the app named in the message. Returns a TurnResult with the Hebrew report."""
        steps = steps if steps is not None else []
        try:
            from engine.qa.pipeline import QARun, find_app, list_apps
        except ImportError as exc:
            text = (settings.tr("סוכן ה-QA צריך את Playwright. תריץ ב-PowerShell:", "The QA agent needs Playwright. Run in PowerShell:") + "\n\n"
                    "```\npython -m pip install playwright\npython -m playwright install chromium\n```\n\n"
                    f"({exc})")
            return TurnResult(True, text, "qa", "", steps, 1)

        apps = list_apps()
        focused = (_managed_projects().get(project) or {}).get("qa_app") if project else None
        app_id = focused if focused in apps else find_app(message, apps)
        if app_id is None:
            names = ", ".join(str(c.get("name", i)) for i, c in apps.items()) or settings.tr(
                "(אין עדיין אפליקציות מוגדרות)", "(no apps configured yet)")
            return TurnResult(True, settings.tr("איזו אפליקציה לבדוק? מוגדרות: ", "Which app should I test? Configured: ") + names,
                              "qa", "", steps, 1)

        refresh = any(w in message for w in ("תרחישים חדשים", "refresh", "מחדש"))
        model_for = {"scenarios": "claude-sonnet", "review": "claude-opus"}

        def on_stage(stage, phase, label, model="", seconds=0.0, ok=True):
            if phase == "start":
                self._starting("qa", stage, label)
            else:
                self._record(steps, Step("qa", stage, model_for.get(stage, "browser"), seconds, ok, label))

        result = QARun(self.router, app_id, on_step=on_stage, refresh_scenarios=refresh).run()
        return TurnResult(result.ok, result.report, "qa", "claude-opus", steps, 1)

    # ---------- builder ----------

    def run_build(self, message, steps=None, project_id=None):
        """The builder changes code in a registered project on its own branch and stops for Ron's approval.
        Returns None when the message names no registered project (the caller then treats it as a question)."""
        from engine import builder

        steps = steps if steps is not None else []
        projects = builder.load_projects()
        if project_id not in projects:
            project_id = builder.find_project(message, projects)
        if project_id is None:
            return None
        task = message.replace("/build", "", 1).strip()

        def on_stage(stage, phase, label, model="", seconds=0.0, ok=True):
            if phase == "start":
                self._starting("builder", stage, label)
            else:
                used = builder.BUILDER_MODEL if stage == "build" else ("claude-opus" if stage == "qa" else "")
                self._record(steps, Step("builder", stage, used, seconds, ok, label))

        try:
            job = builder.BuildJob(self.router, project_id, task, on_step=on_stage)
            result = job.run()
        except builder.BuildError as exc:
            return TurnResult(True, settings.tr("## הבונה לא התחיל", "## The builder did not start") + f"\n\n{exc}",
                              "builder", "", steps, 1)
        text = builder.report_text(result, projects[project_id].get("name", project_id))
        approval = None
        if result.ok:
            approval = {"job_id": result.job_id, "pr_url": result.pr_url, "preview_url": result.preview_url,
                        "project": projects[project_id].get("name", project_id)}
        return TurnResult(True, text, "builder", builder.BUILDER_MODEL, steps, 1, approval=approval)

    def build_intent(self, message, history, project=None):
        """Ron talking straight to the builder: is this a concrete change to a project's code?
        Returns the project id to build in, or None when the builder should just answer."""
        projects = _managed_projects()
        if not projects:
            return None
        lines = "\n".join(f"- {pid}: {cfg.get('name', pid)}" for pid, cfg in projects.items())
        focus = f"Ron is currently focused on the project '{project}'.\n" if project in projects else ""
        prompt = BUILD_INTENT_PROMPT.format(projects=lines, focus=focus, history=_history(history), message=message)
        self._starting("builder", "triage")
        result = self.router.run("classify", prompt)
        duration = sum(a.duration for a in result.attempts)
        parsed = _first_json(result.text) if result.ok else None
        wanted = bool(parsed and parsed.get("build"))
        target = None
        if wanted:
            named = parsed.get("project")
            target = named if named in projects else (project if project in projects else None)
        note = settings.tr("שינוי בקוד", "code change") if target else settings.tr("שאלה, עונה בעצמו", "a question, answering")
        self.on_event(Step("builder", "triage", result.model_key, duration, result.ok, note))
        return target

    # ---------- internals ----------

    def _plan(self, message, history, steps, project=None):
        agent_lines = "\n".join(
            f"- {name}: {agent.definition.splitlines()[0].replace('# Agent:', '').strip()}"
            + (f" (has access to Ron's {', '.join(connectors.granted(name))}"
               + (f"; can prepare actions there for Ron's approval: {', '.join(connectors.write_actions(name))}"
                  if connectors.write_actions(name) else "") + ")"
               if connectors.granted(name) else "")
            for name, agent in self.agents.items()
        )
        projects = _managed_projects()
        project_lines = "\n".join(f"- {pid}: {cfg.get('name', pid)} (also: {', '.join(cfg.get('aliases', []))})"
                                   for pid, cfg in projects.items()) or "(none)"
        if project in projects:
            project_lines += (f"\nRon is now inside the conversation of project '{project}'. Requests to change "
                              f"something refer to it: use mode build with project '{project}'.")
        prompt = settings.with_language(PLAN_PROMPT.format(
            agents=agent_lines, history=_history(history), message=message,
            principles=PRINCIPLES_PATH.read_text(encoding="utf-8"), projects=project_lines))
        self._starting("manager", "routing")
        result = self.router.run("classify", prompt)
        duration = sum(a.duration for a in result.attempts)

        plan = {"mode": "direct", "lead": None, "review": False, "reason": "fallback: routing failed"}
        if result.ok:
            parsed = _first_json(result.text)
            if parsed and parsed.get("mode") == "build" and parsed.get("project") in projects:
                plan = {"mode": "build", "lead": "builder", "project": parsed["project"], "review": False,
                        "reason": parsed.get("reason", "")}
            elif parsed and parsed.get("mode") == "agent" and parsed.get("lead") in self.agents:
                plan = {"mode": "agent", "lead": parsed["lead"], "review": parsed.get("review") is True,
                        "reason": parsed.get("reason", "")}
            elif parsed and parsed.get("mode") == "direct":
                answer = parsed.get("answer")
                plan = {"mode": "direct", "lead": None, "review": False, "reason": parsed.get("reason", ""),
                        "answer": answer.strip() if isinstance(answer, str) and answer.strip() else None}

        if plan["mode"] == "direct":
            lead = _app_agent(message, self.agents)
            if lead:  # the router answered an app request itself; the agent with access must handle it
                plan = {"mode": "agent", "lead": lead, "review": False, "reason": "about Ron's connected app"}

        if plan["mode"] == "build":
            project_name = projects[plan["project"]].get("name", plan["project"])
            note = settings.tr(f"שינוי קוד ב{project_name}: לבונה", f"code change in {project_name}: to the builder")
        elif plan["lead"]:
            note = settings.tr("ניתוב ל", "routed to the ") + _label(plan["lead"]) + (
                settings.tr(", עם ביקורת", ", with review") if plan["review"] else "")
        else:
            note = settings.tr("תשובה ישירה", "direct answer")
        self._record(steps, Step("manager", "routing", result.model_key, duration, result.ok, note))
        return plan

    def _direct(self, message, history, steps):
        prompt = settings.with_language(DIRECT_PROMPT.format(
            today=date.today().isoformat(),
            principles=PRINCIPLES_PATH.read_text(encoding="utf-8"),
            history=_history(history),
            message=message,
        ))
        self._starting("assistant", "direct answer")
        result = self.router.run("quick_lookup", prompt)
        duration = sum(a.duration for a in result.attempts)
        self._record(steps, Step("assistant", "direct answer", result.model_key, duration, result.ok))
        return TurnResult(result.ok, result.text, "assistant", result.model_key, steps, 1)

    def _draft(self, agent_name):
        if self.on_draft is None:
            return None
        return lambda text: self.on_draft(agent_name, text)

    def _starting(self, agent, role, note=""):
        self.on_event(Step(agent, role, "", 0.0, True, note, phase="start"))

    def _record(self, steps, step):
        steps.append(step)
        self.on_event(step)


def _managed_projects():
    try:
        from engine.builder import load_projects
        return load_projects()
    except Exception:
        return {}


def _history(history):
    recent = history[-PLAN_HISTORY_TURNS:]
    return "\n".join(f"Ron: {t['user']}\nAssistant: {t['agent'][:400]}" for t in recent) or "(none)"


APP_WORDS = {
    "Gmail": ("מייל", "אימייל", "דואר", "תיבת", "gmail", "email", "e-mail", "inbox"),
    "Google Calendar": ("יומן", "פגישה", "פגישות", "אירוע", "לוז", "לו\"ז", "calendar", "meeting"),
    "Google Drive": ("דרייב", "drive"),
    "Google Docs": ("גוגל דוקס", "google doc"),
    "Google Sheets": ("גיליון", "שיטס", "google sheet", "spreadsheet"),
    "Google Slides": ("מצגת", "slides"),
    "Spotify": ("ספוטיפיי", "פלייליסט", "spotify", "playlist"),
    "Vercel": ("ורסל", "vercel", "דיפלוי", "deploy"),
    "Supabase": ("סופבייס", "supabase"),
}


def _app_agent(message, agents):
    """The agent to lead a message that is about one of Ron's connected apps, or None.
    Prefers the secretary (Sonnet, made for these tasks), then an agent that can propose actions there."""
    text = (message or "").lower()
    for app, words in APP_WORDS.items():
        if not any(w in text for w in words):
            continue
        holders = [name for name in agents if app in connectors.granted(name)]
        holders.sort(key=lambda name: (name != "secretary", app not in connectors.write_actions(name)))
        if holders:
            return holders[0]
    return None


def _first_json(text):
    """Parse the first JSON object in the text, ignoring anything around it (code fences, notes)."""
    decoder = json.JSONDecoder()
    for start in (i for i, ch in enumerate(text) if ch == "{"):
        try:
            data, _ = decoder.raw_decode(text[start:])
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    return None


def _review_verdict(text):
    match = re.search(r"VERDICT:\s*(DOES NOT HOLD|HOLDS WITH FIXES|HOLDS)", text.upper())
    if not match:
        return "unknown"
    return {"DOES NOT HOLD": "does_not_hold", "HOLDS WITH FIXES": "holds_with_fixes", "HOLDS": "holds"}[match.group(1)]
