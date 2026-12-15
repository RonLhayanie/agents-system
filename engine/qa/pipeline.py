"""
QA agent pipeline. One run = recon -> scenarios -> execution -> review -> report.

1. Recon (no AI): log in as the test user on desktop and mobile, visit every navigation item,
   take screenshots, record visible controls, console errors, failed requests and load time.
2. Scenarios (Sonnet, read-only access to the app's code): write test scenarios as safe JSON steps,
   grounded in what recon actually saw. Saved per app and reused as a regression suite.
3. Execution: run every scenario in a fresh logged-in browser, on its devices.
4. Review (Opus, reads the screenshots and the code): ranked bugs with repro steps, a functionality check,
   and a harsh critique as a real user. Written in Hebrew for Ron.

The report is saved to memory/qa/<app>-<date>.md and the run folder qa/runs/<app>/<timestamp>/.
"""

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import yaml

from engine.memory import MEMORY_DIR
from engine.settings import with_language
from engine.qa.browser import DEVICES, Budget, Session, open_playwright

ROOT = Path(__file__).resolve().parent.parent.parent
QA_DIR = ROOT / "qa"
APPS_DIR = QA_DIR / "apps"
RUNS_DIR = QA_DIR / "runs"
READ_ONLY_TOOLS = "Read,Glob,Grep"
MAX_SCENARIOS = 8
MAX_STEPS = 18
ALLOWED_ACTIONS = {"goto", "click", "fill", "press", "upload", "wait", "wait_for_text",
                   "expect_text", "expect_visible", "screenshot"}

SCENARIO_PROMPT = """\
You are a senior QA engineer. Write end-to-end test scenarios for the web app "{name}".

What the app is: {description}
The app's source code is in this folder (read-only): {code_path}
Read the main components and API routes to understand the real features before writing scenarios.

What a real browser saw after logging in as the test user (recon):
{recon}

Write up to {max_scenarios} scenarios covering the most important user flows and the riskiest features.
Prefer flows a real user does every day. Include at least one scenario for each main tab or screen.

Each step is one of:
  {{"action": "click", "text": "<visible text>"}}            (or "selector": "<css>", "label": "...", "placeholder": "...")
  {{"action": "fill", "placeholder": "<placeholder>", "value": "<text>"}}   (or label / selector)
  {{"action": "press", "key": "Enter"}}
  {{"action": "upload", "fixture": "meal.jpg"}}               (only meal.jpg exists; use for photo features)
  {{"action": "wait", "ms": 2000}}
  {{"action": "wait_for_text", "text": "<text>", "timeout_ms": 60000}}   (for slow AI answers)
  {{"action": "expect_text", "text": "<text that must appear>"}}
  {{"action": "expect_visible", "selector": "<css>"}}
  {{"action": "screenshot", "name": "<short-english-name>"}}
  {{"action": "goto", "path": "/<path on this app>"}}

Rules:
- Use texts and placeholders that recon actually saw or that you found in the code. Hebrew texts must match exactly.
- The test user is already logged in when each scenario starts, on the app's home screen.
- Never delete data, reset, log out, change passwords or pay. Those steps are blocked anyway.
- At most {max_steps} steps per scenario. End each scenario with a screenshot.
- "devices": ["mobile"], ["desktop"] or ["mobile", "desktop"]. The app targets phones first.

Return ONLY JSON, no other text:
{{"scenarios": [{{"name": "...", "goal": "...", "devices": ["mobile"], "steps": [...]}}]}}"""

REVIEW_PROMPT = """\
You are two people at once:
1. A senior QA engineer who finds real bugs and reports them precisely.
2. A demanding real user who downloaded "{name}" from the App Store and is looking for a reason to delete it.

What the app is: {description}
Source code (read-only): {code_path}
Screenshots of this run are PNG files in the current folder: {shots}
Read the screenshots with the Read tool. Look at them carefully on both mobile and desktop.
Read code where it helps you explain a bug's cause.
Screenshots are full-page captures: a fixed bottom tab bar or header can appear in the middle of the image.
That is a capture artifact, not a bug. Do not report it.

Recon results:
{recon}

Scenario results:
{results}

Console errors and failed requests:
{errors}

Write the report for Ron, the developer, in natural fluent Hebrew. Technical terms, file names and code in English.
Be honest and harsh where it is deserved, specific everywhere, and never invent a bug you did not see evidence for.
If a failure looks like a problem in the test itself (wrong text, slow AI) rather than the app, say so.

Structure:
## שורה תחתונה
Two or three sentences: is this ready for real users, and what is the single biggest problem.
## באגים
Ranked: קריטי / גבוה / בינוני / נמוך. For each: what happens, how to reproduce, evidence (screenshot or error), likely cause in the code if you found it.
## מה עובד
Short list of flows that passed.
## ביקורת משתמש
The harsh user's view: first impression, confusing places, ugly or broken layout, missing feedback, what would make them delete the app. Point to specific screenshots.
## 5 תיקונים לעשות קודם
Ordered by impact.
"""


@dataclass
class QAResult:
    ok: bool
    report: str
    run_dir: Path = None
    report_path: Path = None
    stats: dict = field(default_factory=dict)


def list_apps():
    APPS_DIR.mkdir(parents=True, exist_ok=True)
    apps = {}
    for path in sorted(APPS_DIR.glob("*.yaml")):
        try:
            config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError:
            continue
        config["id"] = path.stem
        apps[path.stem] = config
    return apps


def find_app(message, apps):
    text = message.lower()
    for app_id, config in apps.items():
        names = [app_id, str(config.get("name", ""))] + [str(a) for a in config.get("aliases", [])]
        if any(n and n.lower() in text for n in names):
            return app_id
    return next(iter(apps)) if len(apps) == 1 else None


class QARun:
    def __init__(self, router, app_id, on_step=None, refresh_scenarios=False, url=None, extra_headers=None):
        """url: test this address instead of the configured one (e.g. a Vercel preview).
        extra_headers: sent with every request (e.g. Vercel's protection bypass header for previews)."""
        self.router = router
        self.apps = list_apps()
        if app_id not in self.apps:
            raise KeyError(f"no QA config for '{app_id}' in {APPS_DIR}")
        self.app = self.apps[app_id]
        self.app_id = app_id
        self.url = url or self.app["url"]
        self.extra_headers = extra_headers
        self.on_step = on_step or (lambda stage, phase, note="", model="", seconds=0.0, ok=True: None)
        self.refresh = refresh_scenarios
        self.run_dir = RUNS_DIR / app_id / datetime.now().strftime("%Y-%m-%d_%H-%M")
        self.shots_dir = self.run_dir
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.budget = Budget()
        self.errors = {"console": [], "requests": []}
        self.shots = []

    # ---------- stages ----------

    def run(self):
        try:
            return self._run()
        except Exception as exc:
            report = (f"## שורה תחתונה\nהבדיקה של {self.app.get('name', self.app_id)} נעצרה בגלל תקלה במערכת הבדיקה, "
                      f"לא באפליקציה:\n\n`{exc}`\n\nמה שנאסף עד עכשיו נשמר בתיקייה `{self.run_dir}`.")
            return self._finish(QAResult(False, report, self.run_dir))

    def _run(self):
        started = time.time()
        playwright = open_playwright()
        try:
            recon = self._stage("recon", "סיור באפליקציה", lambda: self._recon(playwright))
            if not recon.get("logged_in"):
                return self._finish(QAResult(False, self._login_failed_report(recon), self.run_dir))

            scenarios = self._stage("scenarios", "כתיבת תרחישים", lambda: self._scenarios(recon))
            results = self._stage("execute", "הרצת תרחישים", lambda: self._execute(playwright, scenarios))
        finally:
            playwright.stop()

        report = self._stage("review", "ביקורת ודוח", lambda: self._review(recon, results))
        stats = {
            "scenarios": len(results),
            "passed": sum(1 for r in results if r["passed"]),
            "console_errors": len(self.errors["console"]),
            "failed_requests": len(self.errors["requests"]),
            "minutes": round((time.time() - started) / 60, 1),
        }
        return self._finish(QAResult(bool(report), report or "הביקורת נכשלה. התוצאות הגולמיות נשמרו בתיקיית הריצה.",
                                     self.run_dir, stats=stats))

    def _stage(self, stage, label, work):
        self.on_step(stage, "start", label)
        t0 = time.time()
        try:
            value = work()
            self.on_step(stage, "done", label, seconds=round(time.time() - t0, 1), ok=True)
            return value
        except Exception as exc:
            self.on_step(stage, "done", f"{label}: {exc}", seconds=round(time.time() - t0, 1), ok=False)
            raise

    def _recon(self, playwright):
        recon = {"logged_in": False, "devices": {}}
        for device in DEVICES:
            session = Session(playwright, self.url, device, self.shots_dir, self.budget, self.extra_headers)
            try:
                load = session.open("/")
                login = session.login(self.app.get("username", "test"), self.app.get("password", "test"))
                info = {"first_load_seconds": load, "login": login, "views": []}
                if login["ok"]:
                    recon["logged_in"] = True
                    dialog = session.open_dialog_title()
                    if dialog:
                        # e.g. onboarding for a new user: record it as its own view, then close it to continue
                        session.screenshot("dialog-on-start")
                        info["views"].append(self._view_snapshot(session, f"dialog on start: {dialog}"))
                        info["closed_start_dialog"] = session.close_dialog()
                    session.screenshot("home")
                    info["views"].append(self._view_snapshot(session, "home"))
                    for item in session.nav_items():
                        try:
                            session.click_nav(item)
                            if session.open_dialog_title():
                                session.close_dialog()
                            session.screenshot(f"tab-{item}")
                            info["views"].append(self._view_snapshot(session, item))
                        except Exception as exc:
                            info["views"].append({"view": item, "error": str(exc).splitlines()[0][:200]})
                else:
                    session.screenshot("login-failed")
                recon["devices"][device] = info
            finally:
                self._collect(session)
                session.close()
        return recon

    def _view_snapshot(self, session, name):
        return {"view": name, "controls": session.controls(), "text": session.visible_text(700)}

    def _scenarios(self, recon):
        saved = APPS_DIR / f"{self.app_id}.scenarios.json"
        if saved.exists() and not self.refresh:
            data = json.loads(saved.read_text(encoding="utf-8"))
            return data["scenarios"]

        prompt = SCENARIO_PROMPT.format(
            name=self.app.get("name", self.app_id),
            description=self.app.get("description", ""),
            code_path=self.app.get("code_path", "(not available)"),
            recon=json.dumps(self._recon_summary(recon), ensure_ascii=False, indent=1)[:20000],
            max_scenarios=MAX_SCENARIOS,
            max_steps=MAX_STEPS,
        )
        result = self.router.run_chain(
            ["claude-sonnet"], prompt, task_type="qa_scenarios",
            cwd=self.run_dir, tools=READ_ONLY_TOOLS, add_dirs=self._code_dirs(),
        )
        if not result.ok:
            raise RuntimeError("scenario writing failed: " + (result.attempts[-1].error if result.attempts else ""))
        scenarios = validate_scenarios(_first_json(result.text))
        if not scenarios:
            raise RuntimeError("the model returned no valid scenarios")
        saved.write_text(json.dumps({"written": datetime.now().isoformat(timespec="seconds"),
                                     "scenarios": scenarios}, ensure_ascii=False, indent=1), encoding="utf-8")
        return scenarios

    def _execute(self, playwright, scenarios):
        results = []
        for scenario in scenarios:
            for device in scenario.get("devices", ["mobile"]):
                session = Session(playwright, self.url, device, self.shots_dir, self.budget, self.extra_headers)
                record = {"name": scenario["name"], "device": device, "steps": [], "passed": True}
                try:
                    login = session.login(self.app.get("username", "test"), self.app.get("password", "test"))
                    if not login["ok"]:
                        record.update(passed=False, steps=[{"step": "login", "status": "failed", "detail": login["detail"]}])
                    else:
                        for step in scenario["steps"]:
                            status, detail = session.run_step(step)
                            record["steps"].append({"step": step, "status": status, "detail": detail})
                            if status == "failed":
                                record["passed"] = False
                                session.screenshot(f"fail-{scenario['name']}")
                                break
                    record["console_errors"] = session.console_errors[:10]
                finally:
                    self._collect(session)
                    session.close()
                results.append(record)
        (self.run_dir / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
        return results

    def _review(self, recon, results):
        prompt = with_language(REVIEW_PROMPT.format(
            name=self.app.get("name", self.app_id),
            description=self.app.get("description", ""),
            code_path=self.app.get("code_path", "(not available)"),
            shots=", ".join(_review_shots(self.shots)) or "(none)",
            recon=json.dumps(self._recon_summary(recon), ensure_ascii=False, indent=1)[:12000],
            results=json.dumps(_compact_results(results), ensure_ascii=False, indent=1)[:15000],
            errors=json.dumps({"console": self.errors["console"][:40], "requests": self.errors["requests"][:40]},
                              ensure_ascii=False, indent=1)[:8000],
        ))
        result = self.router.run_chain(
            ["claude-opus"], prompt, task_type="qa_review",
            cwd=self.run_dir, tools=READ_ONLY_TOOLS, add_dirs=self._code_dirs(),
        )
        return result.text if result.ok else ""

    # ---------- helpers ----------

    def _collect(self, session):
        self.errors["console"] += [f"[{session.device}] {e}" for e in session.console_errors]
        self.errors["requests"] += [dict(r, device=session.device) for r in session.failed_requests]
        self.shots += session.shots

    def _code_dirs(self):
        path = self.app.get("code_path")
        return [path] if path and Path(path).exists() else []

    def _recon_summary(self, recon):
        return {
            device: {
                "first_load_seconds": info.get("first_load_seconds"),
                "login": info.get("login", {}).get("detail"),
                "views": info.get("views", []),
            }
            for device, info in recon.get("devices", {}).items()
        }

    def _login_failed_report(self, recon):
        details = "; ".join(f"{d}: {i.get('login', {}).get('detail')}" for d, i in recon.get("devices", {}).items())
        return (f"## שורה תחתונה\nלא הצלחתי להתחבר ל-{self.app.get('name', self.app_id)} עם משתמש הבדיקה, "
                f"אז לא נבדק כלום מעבר למסך הכניסה.\n\nפרטים: {details}\n\n"
                f"תוודא שהמשתמש `{self.app.get('username')}` קיים ושהסיסמה נכונה, ותריץ שוב.")

    def _finish(self, result):
        result.run_dir = self.run_dir
        (self.run_dir / "report.md").write_text(result.report, encoding="utf-8")
        qa_memory = MEMORY_DIR / "qa"
        qa_memory.mkdir(parents=True, exist_ok=True)
        path = qa_memory / f"{self.app_id}-{datetime.now():%Y-%m-%d_%H-%M}.md"
        header = f"# QA: {self.app.get('name', self.app_id)} ({datetime.now():%Y-%m-%d %H:%M})\n\n"
        if result.stats:
            s = result.stats
            header += (f"תרחישים שעברו: {s['passed']}/{s['scenarios']} · שגיאות קונסול: {s['console_errors']} · "
                       f"בקשות שנכשלו: {s['failed_requests']} · משך: {s['minutes']} דקות\n\n")
        path.write_text(header + result.report, encoding="utf-8")
        result.report_path = path
        return result


def validate_scenarios(data):
    """Keep only well-formed scenarios and steps; never trust the model's structure."""
    clean = []
    for scenario in (data or {}).get("scenarios", [])[:MAX_SCENARIOS] if isinstance(data, dict) else []:
        if not isinstance(scenario, dict) or not isinstance(scenario.get("steps"), list):
            continue
        steps = [s for s in scenario["steps"][:MAX_STEPS]
                 if isinstance(s, dict) and s.get("action") in ALLOWED_ACTIONS]
        devices = [d for d in scenario.get("devices", ["mobile"]) if d in DEVICES] or ["mobile"]
        if steps:
            clean.append({
                "name": str(scenario.get("name", "scenario"))[:80],
                "goal": str(scenario.get("goal", ""))[:300],
                "devices": devices,
                "steps": steps,
            })
    return clean


def _review_shots(shots, limit=30):
    """Recon and failure screenshots first (they matter most), then the rest, capped."""
    first = [s for s in shots if "-tab-" in s or s.endswith("-home.png") or "-fail-" in s or "login" in s
             or "dialog" in s]
    rest = [s for s in shots if s not in first]
    return (first + rest)[:limit]


def _compact_results(results):
    out = []
    for r in results:
        failed = next((s for s in r["steps"] if s["status"] == "failed"), None)
        blocked = [s["detail"] for s in r["steps"] if s["status"] == "blocked"]
        out.append({
            "scenario": r["name"],
            "device": r["device"],
            "passed": r["passed"],
            "steps_run": len(r["steps"]),
            "failed_step": failed,
            "blocked": blocked,
            "console_errors": r.get("console_errors", []),
        })
    return out


def _first_json(text):
    decoder = json.JSONDecoder()
    for start in (i for i, ch in enumerate(text) if ch == "{"):
        try:
            data, _ = decoder.raw_decode(text[start:])
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            continue
    return None
