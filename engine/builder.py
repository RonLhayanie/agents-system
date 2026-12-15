"""
The builder: changes code in one of Ron's projects, on its own branch, and stops for Ron's approval.

    job = BuildJob(router, "coach-app", "Fix the cut-off chips row on mobile", on_step=...)
    result = job.run()          # branch -> edits -> checks -> commit -> push -> pull request -> preview -> QA
    approve(job_id) / reject(job_id)

What the model may do is limited in code, not by instructions:
- Every tool call goes through engine/guard.py first (a Claude Code hook): files only inside the project,
  protected paths refused, shell commands only from the project's list, no push/merge/deploy/delete.
- Everything with consequences is done here, by code: creating the branch, committing, pushing to the
  branch, opening the pull request. Merging to main (which deploys production) happens only in approve(),
  which runs only when Ron presses the approval button.
- After the model finishes, the diff is checked again; a change to a protected path cancels the whole job.
"""

import json
import re
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

import yaml

from engine import guard
from engine.settings import tr, with_language
from engine.providers import hidden_process_options, run_claude

ROOT = Path(__file__).resolve().parent.parent
JOBS_DIR = ROOT / "logs" / "builds"
POLICY_PATH = ROOT / "config" / "builder_policy.yaml"
PROJECTS_PATH = ROOT / "config" / "projects.yaml"
SECRETS_PATH = ROOT / "config" / "secrets.yaml"
GUARD_PATH = ROOT / "engine" / "guard.py"

BUILDER_MODEL = "claude-sonnet"
PREVIEW_WAIT_SECONDS = 600
PREVIEW_POLL_SECONDS = 15
GIT_TIMEOUT = 180

BUILD_PROMPT = """You are the builder agent in Ron's agent system. You change code in ONE project: {name}.
You are already on a fresh branch ({branch}) in the project folder. Ron reviews everything before it ships.

The task:
{task}

Rules (enforced by a guard; a blocked call means: do not try to work around it, say so in your report):
- Change only what the task needs. No unrelated refactors, renames or formatting changes.
- Do not commit, push, switch branches or deploy. The system does that after you finish.
- Shell commands allowed in this project, nothing else: {commands}
- Protected paths you cannot change: {protected}
- Never read or print secrets (.env files).
- Before you finish, run the project's build or check command if one is on the list, and fix what it reports.
- If the task is unclear or cannot be done safely, change nothing and explain why.

When you are done, answer in Hebrew (code, file names and commands stay in English):
1. מה שיניתי ולמה, בכמה משפטים.
2. רשימת הקבצים ששיניתי.
3. מה בדקתי (build/lint) ומה יצא.
4. מה Ron צריך לבדוק בעצמו.
"""


@dataclass
class BuildResult:
    ok: bool
    job_id: str
    status: str
    summary: str
    branch: str = ""
    pr_url: str = ""
    preview_url: str = ""
    qa_report: str = ""
    files: list = field(default_factory=list)


class BuildError(Exception):
    pass


# ---------- config ----------

def load_projects(path=PROJECTS_PATH):
    return (yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}).get("projects", {})


def load_policy(path=POLICY_PATH):
    return yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}


def find_project(message, projects):
    text = (message or "").lower()
    for pid, cfg in projects.items():
        names = [pid, str(cfg.get("name", ""))] + [str(a) for a in cfg.get("aliases", [])]
        if any(n and n.lower() in text for n in names):
            return pid
    return None


def _secret(*keys):
    if not SECRETS_PATH.exists():
        return None
    value = yaml.safe_load(SECRETS_PATH.read_text(encoding="utf-8")) or {}
    for key in keys:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def _console_python():
    """The hook must run with python.exe: under pythonw stderr does not exist, and the block message would be lost."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        candidate = exe.with_name("python.exe")
        if candidate.exists():
            return str(candidate)
    return str(exe)


def _slug(text):
    ascii_words = re.findall(r"[a-zA-Z0-9]+", text.lower())
    return "-".join(ascii_words[:5])[:40] or "task"


# ---------- shell helpers ----------

def _cmd(args, cwd, timeout=GIT_TIMEOUT):
    exe = shutil.which(args[0])
    if exe is None:
        raise BuildError(f"'{args[0]}' was not found on PATH")
    try:
        proc = subprocess.run([exe] + list(args[1:]), cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
                              **hidden_process_options())
    except subprocess.TimeoutExpired:
        raise BuildError(f"{' '.join(args[:3])} timed out")
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def _must(args, cwd, what):
    code, out, err = _cmd(args, cwd)
    if code != 0:
        raise BuildError(f"{what} failed: {err or out}")
    return out


# ---------- the job ----------

class BuildJob:
    def __init__(self, router, project_id, task, on_step=None, model=None, projects=None, policy=None):
        self.router = router
        self.projects = projects if projects is not None else load_projects()
        if project_id not in self.projects:
            raise BuildError(f"unknown project '{project_id}'")
        self.project_id = project_id
        self.project = self.projects[project_id]
        self.policy = policy if policy is not None else load_policy()
        self.task = task.strip()
        self.model_key = model or BUILDER_MODEL
        self.on_step = on_step or (lambda stage, phase, note="", model="", seconds=0.0, ok=True: None)
        self.root = Path(self.project["path"])
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.job_id = f"{project_id}-{stamp}"
        self.branch = f"{self.policy.get('branch_prefix', 'agents/')}{stamp}-{_slug(self.task)}"
        self.main = self.project.get("main", "main")
        self.dir = JOBS_DIR / self.job_id
        self.state = {"job_id": self.job_id, "project": project_id, "task": self.task, "branch": self.branch,
                      "status": "started", "created": datetime.now().isoformat(timespec="seconds")}

    # ---------- public ----------

    def run(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        try:
            self._stage("prepare", tr("הכנת בראנץ'", "preparing a branch"), self._prepare)
            summary = self._stage("build", tr("הבונה עובד", "the builder is working"), self._build)
            files = self._stage("check", tr("בדיקת השינויים", "checking the changes"), self._check)
            self._stage("push", tr("commit ו-push לבראנץ'", "commit and push to the branch"), lambda: self._push(summary))
            pr_url = self._stage("pr", tr("פתיחת pull request", "opening a pull request"), lambda: self._open_pr(summary))
            preview = ""
            qa_report = ""
            if self.project.get("vercel"):
                preview = self._stage("preview", tr("מחכה ל-preview ב-Vercel", "waiting for the Vercel preview"),
                                      self._wait_for_preview)
            if preview and self.project.get("qa_app"):
                qa_report = self._stage("qa", tr("בודק QA על ה-preview", "QA on the preview"), lambda: self._qa(preview))
            self._save(status="awaiting_approval", summary=summary, files=files, pr_url=pr_url,
                       preview_url=preview, qa_report=qa_report)
            return BuildResult(True, self.job_id, "awaiting_approval", summary, self.branch, pr_url, preview,
                               qa_report, files)
        except BuildError as exc:
            self._set_aside_changes()
            self._back_to_main()
            self._save(status="failed", error=str(exc))
            return BuildResult(False, self.job_id, "failed", str(exc), self.branch)

    # ---------- stages ----------

    def _stage(self, stage, label, work):
        self.on_step(stage, "start", label)
        t0 = time.time()
        try:
            value = work()
        except BuildError:
            self.on_step(stage, "done", label, seconds=round(time.time() - t0, 1), ok=False)
            raise
        self.on_step(stage, "done", label, seconds=round(time.time() - t0, 1), ok=True)
        return value

    def _prepare(self):
        if not (self.root / ".git").exists():
            raise BuildError(f"{self.root} is not a git repository")
        if _must(["git", "status", "--porcelain"], self.root, "git status"):
            raise BuildError(tr("יש בפרויקט שינויים שלא נשמרו. תעשה commit או תבטל אותם, ואז נריץ שוב.",
                                "The project has uncommitted changes. Commit or discard them, then run again."))
        _must(["git", "fetch", "origin"], self.root, "git fetch")
        _must(["git", "checkout", "-B", self.branch, f"origin/{self.main}"], self.root, "creating the branch")
        self._save(status="building")

    def _build(self):
        settings = self.dir / "claude_settings.json"
        python_exe = _console_python().replace("\\", "/")
        guard_path = str(GUARD_PATH).replace("\\", "/")
        hook = f'"{python_exe}" "{guard_path}" --project {self.project_id}'
        settings.write_text(json.dumps({
            "hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": hook}]}]}
        }, indent=2), encoding="utf-8")

        rules = guard.rules_from(self.project, self.policy)
        prompt = with_language(BUILD_PROMPT.format(
            name=self.project.get("name", self.project_id), branch=self.branch, task=self.task,
            commands=", ".join(rules["commands"]) or "(none)", protected=", ".join(rules["protected"]),
        ))
        spec = self.router.models.get(self.model_key, {})
        if spec.get("provider") != "claude":
            raise BuildError(f"the builder needs a Claude model, got '{self.model_key}'")
        result = run_claude(
            spec["id"], prompt, str(self.root),
            tools="Read,Glob,Grep,Edit,Write,MultiEdit,Bash,TodoWrite,WebSearch,WebFetch",
            disallowed="NotebookEdit,Task",
            permission_mode="acceptEdits",
            settings=settings,
            timeout=int(self.policy.get("timeout_minutes", 30)) * 60,
        )
        (self.dir / "builder_answer.md").write_text(result.text or result.error, encoding="utf-8")
        if not result.ok:
            raise BuildError(tr("הבונה לא סיים: ", "The builder did not finish: ") + result.error[:400])
        return result.text

    def _check(self):
        """Code-side second check: the guard stops bad tool calls; this stops a bad end state."""
        head = _must(["git", "rev-parse", "--abbrev-ref", "HEAD"], self.root, "git rev-parse")
        if head != self.branch:
            raise BuildError(tr(f"הבונה עבר לבראנץ' אחר ({head}). השינויים לא נשמרו.",
                                f"The builder switched to another branch ({head}). The changes were not kept."))
        status = _must(["git", "status", "--porcelain", "--untracked-files=all"], self.root, "git status")
        files = [line[3:].strip().strip('"').split(" -> ")[-1] for line in status.splitlines() if line.strip()]
        if not files:
            raise BuildError(tr("הבונה לא שינה אף קובץ. התשובה שלו נשמרה ב-", "The builder changed no files. Its answer is in ")
                             + str(self.dir / "builder_answer.md"))
        rules = guard.rules_from(self.project, self.policy)
        blocked = [f for f in files if guard.is_protected(f.replace("\\", "/"), rules)]
        if blocked:
            raise BuildError(tr("הבונה שינה קבצים מוגנים, והשינויים בוטלו: ", "The builder changed protected files, so the changes were undone: ")
                             + ", ".join(blocked))
        return files

    def _push(self, summary):
        first = next((ln.strip(" #*-1.") for ln in summary.splitlines() if ln.strip()), self.task)[:72]
        _must(["git", "add", "-A"], self.root, "git add")
        _must(["git", "commit", "-m", f"agents: {self.task[:60]}", "-m", first], self.root, "git commit")
        _must(["git", "push", "-u", "origin", self.branch], self.root, "git push")
        self._save(status="pushed")

    def _open_pr(self, summary):
        body = f"**Task:** {self.task}\n\n{summary}\n\n---\nOpened by the builder agent. Merge only from the agents app."
        out = _must(["gh", "pr", "create", "--repo", self.project["repo"], "--base", self.main, "--head", self.branch,
                     "--title", f"agents: {self.task[:70]}", "--body", body], self.root, "gh pr create")
        url = next((w for w in out.split() if w.startswith("https://")), out)
        self._save(pr_url=url)
        self._back_to_main()
        return url

    def _wait_for_preview(self):
        repo = self.project["repo"]
        deadline = time.time() + PREVIEW_WAIT_SECONDS
        while time.time() < deadline:
            code, out, _ = _cmd(["gh", "api", f"repos/{repo}/deployments?ref={self.branch}&per_page=5"], self.root)
            if code == 0 and out:
                try:
                    deployments = json.loads(out)
                except ValueError:
                    deployments = []
                for dep in deployments:
                    c2, o2, _ = _cmd(["gh", "api", f"repos/{repo}/deployments/{dep['id']}/statuses"], self.root)
                    statuses = json.loads(o2) if c2 == 0 and o2 else []
                    for st in statuses:
                        if st.get("state") == "success":
                            url = st.get("environment_url") or st.get("target_url") or ""
                            if url:
                                self._save(preview_url=url)
                                return url
                        if st.get("state") in ("failure", "error"):
                            raise BuildError(tr("ה-preview ב-Vercel נכשל. הלוג: ", "The Vercel preview failed. Log: ")
                                             + (st.get("target_url") or ""))
            time.sleep(PREVIEW_POLL_SECONDS)
        return ""

    def _qa(self, preview_url):
        try:
            from engine.qa.pipeline import QARun
        except ImportError:
            return tr("בודק ה-QA לא רץ: Playwright לא מותקן.", "QA did not run: Playwright is not installed.")
        headers = None
        bypass = _secret("vercel_bypass", self.project_id)
        if bypass:
            headers = {"x-vercel-protection-bypass": str(bypass), "x-vercel-set-bypass-cookie": "true"}
        result = QARun(self.router, self.project["qa_app"], url=preview_url, extra_headers=headers).run()
        return result.report

    # ---------- state ----------

    def _set_aside_changes(self):
        """On failure: save any uncommitted work as a patch in the job folder, then clean the working copy.
        The repo was clean when the job started, so everything removed here is the builder's own work."""
        try:
            code, head, _ = _cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], self.root)
            if code != 0 or head != self.branch:
                return
            code, status, _ = _cmd(["git", "status", "--porcelain"], self.root)
            if code != 0 or not status:
                return
            _cmd(["git", "add", "-A"], self.root)
            _, patch, _ = _cmd(["git", "diff", "--cached", "--binary"], self.root)
            (self.dir / "changes.patch").write_text(patch + "\n", encoding="utf-8")
            _cmd(["git", "reset", "--hard", "HEAD"], self.root)
            _cmd(["git", "clean", "-fd"], self.root)
        except BuildError:
            pass

    def _back_to_main(self):
        try:
            _cmd(["git", "checkout", self.main], self.root)
        except BuildError:
            pass

    def _save(self, **changes):
        self.state.update(changes)
        self.state["updated"] = datetime.now().isoformat(timespec="seconds")
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "job.json").write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------- approval (called only from Ron's button) ----------

def load_job(job_id):
    path = JOBS_DIR / job_id / "job.json"
    if not re.fullmatch(r"[A-Za-z0-9_.\-]+", job_id or "") or not path.exists():
        raise BuildError("unknown job")
    return json.loads(path.read_text(encoding="utf-8")), path


def all_jobs():
    """Every saved job, oldest first."""
    jobs = []
    for path in sorted(JOBS_DIR.glob("*/job.json"), key=lambda q: q.stat().st_mtime):
        try:
            jobs.append(json.loads(path.read_text(encoding="utf-8")))
        except ValueError:
            continue
    return jobs


def pending_jobs():
    jobs = []
    for path in sorted(JOBS_DIR.glob("*/job.json")):
        try:
            job = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if job.get("status") == "awaiting_approval":
            jobs.append(job)
    return jobs


def approve(job_id, projects=None):
    """Merges the pull request. For a Vercel project this deploys production."""
    job, path = load_job(job_id)
    if job.get("status") != "awaiting_approval":
        raise BuildError(f"job is {job.get('status')}, not awaiting approval")
    project = (projects or load_projects())[job["project"]]
    root = Path(project["path"])
    _must(["gh", "pr", "merge", job["pr_url"], "--squash", "--delete-branch"], root, "gh pr merge")
    _cmd(["git", "checkout", project.get("main", "main")], root)
    _cmd(["git", "pull", "--ff-only"], root)
    _cmd(["git", "branch", "-D", job["branch"]], root)
    job.update(status="merged", decided=datetime.now().isoformat(timespec="seconds"))
    path.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
    return job


def reject(job_id, projects=None):
    job, path = load_job(job_id)
    if job.get("status") != "awaiting_approval":
        raise BuildError(f"job is {job.get('status')}, not awaiting approval")
    project = (projects or load_projects())[job["project"]]
    root = Path(project["path"])
    _must(["gh", "pr", "close", job["pr_url"], "--delete-branch"], root, "gh pr close")
    _cmd(["git", "checkout", project.get("main", "main")], root)
    _cmd(["git", "branch", "-D", job["branch"]], root)
    job.update(status="rejected", decided=datetime.now().isoformat(timespec="seconds"))
    path.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
    return job


def report_text(result, project_name):
    """The message for the chat, in the interface language."""
    if not result.ok:
        return tr("## הבונה נעצר", "## The builder stopped") + f"\n\n{result.summary}"
    parts = [tr("## הבונה סיים: ", "## The builder finished: ") + project_name, "", result.summary, "",
             tr("**בראנץ':** ", "**Branch:** ") + f"`{result.branch}`", f"**Pull request:** {result.pr_url}"]
    if result.preview_url:
        parts.append(f"**Preview:** {result.preview_url}")
    elif result.pr_url:
        parts.append(tr("**Preview:** לא נמצא תוך 10 דקות. אפשר לבדוק ב-pull request.",
                        "**Preview:** not found within 10 minutes. Check the pull request."))
    if result.qa_report:
        parts += ["", "---", "", tr("### דוח QA על ה-preview", "### QA report on the preview"), "", result.qa_report]
    parts += ["", tr("שום דבר לא עלה לפרודקשן. כדי למזג, לחץ על אישור למטה.",
                     "Nothing went to production. To merge, press approve below.")]
    return "\n".join(parts)
