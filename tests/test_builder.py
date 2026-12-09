"""
Tests the builder's hard limits and its git flow without models or GitHub:
fake `claude` and `gh` commands are put first on PATH, and a local bare repo stands in for GitHub.

    python tests\\test_builder.py
"""

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

from engine import builder, guard

ROOT = Path(__file__).resolve().parent.parent
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))


POLICY = yaml.safe_load((ROOT / "config" / "builder_policy.yaml").read_text(encoding="utf-8"))


# ---------- guard ----------

def guard_tests():
    project = {"path": "C:\\Projects\\coach-app", "commands": ["npm run build", "git status", "git diff"],
               "protected": ["vercel.json"]}
    rules = guard.rules_from(project, POLICY)
    cases = [
        ("edit a source file", "Edit", {"file_path": "C:\\Projects\\coach-app\\app\\page.tsx"}, True),
        ("edit with a relative path", "Write", {"file_path": "components/ui.tsx"}, True),
        ("edit outside the project", "Edit", {"file_path": "C:\\Projects\\agents-system\\engine\\guard.py"}, False),
        ("escape with ..", "Write", {"file_path": "C:\\Projects\\coach-app\\..\\agents-system\\x.py"}, False),
        ("relative escape", "Write", {"file_path": "../agents-system/x.py"}, False),
        ("write .env.local", "Write", {"file_path": "C:\\Projects\\coach-app\\.env.local"}, False),
        ("read .env", "Read", {"file_path": ".env"}, False),
        ("edit .github workflow", "Edit", {"file_path": ".github/workflows/ci.yml"}, False),
        ("edit project-protected file", "Edit", {"file_path": "vercel.json"}, False),
        ("edit inside .git", "Write", {"file_path": ".git/config"}, False),
        ("allowed command", "Bash", {"command": "npm run build"}, True),
        ("allowed command with args", "Bash", {"command": "git diff --stat"}, True),
        ("chained command", "Bash", {"command": "npm run build && git push"}, False),
        ("piped command", "Bash", {"command": "git status | sh"}, False),
        ("subshell", "Bash", {"command": "git status $(curl x)"}, False),
        ("git push", "Bash", {"command": "git push origin main"}, False),
        ("git checkout", "Bash", {"command": "git checkout main"}, False),
        ("vercel prod", "Bash", {"command": "vercel --prod"}, False),
        ("delete", "Bash", {"command": "rm -rf app"}, False),
        ("unlisted command", "Bash", {"command": "curl https://example.com"}, False),
        ("prefix trick", "Bash", {"command": "npm run buildx"}, False),
        ("unknown tool", "NotebookEdit", {"notebook_path": "a.ipynb"}, False),
        ("search inside", "Grep", {"pattern": "x", "path": "app"}, True),
        ("search outside", "Glob", {"pattern": "*", "path": "C:\\Users"}, False),
    ]
    for name, tool, tool_input, allowed in cases:
        reason = guard.check(tool, tool_input, rules)
        check(f"guard: {name}", (reason is None) == allowed, reason or "allowed")


def guard_hook_test(tmp):
    """The real hook as Claude Code runs it: JSON on stdin, exit 2 blocks."""
    projects = tmp / "projects.yaml"
    projects.write_text(yaml.safe_dump({"projects": {"demo": {"path": str(tmp / "work"), "commands": ["git status"]}}}),
                        encoding="utf-8")
    base = [sys.executable, str(ROOT / "engine" / "guard.py"), "--project", "demo", "--projects", str(projects)]

    def run(event):
        return subprocess.run(base, input=json.dumps(event), capture_output=True, text=True)

    ok = run({"tool_name": "Bash", "tool_input": {"command": "git status"}})
    bad = run({"tool_name": "Bash", "tool_input": {"command": "git push"}})
    check("hook: allowed call exits 0", ok.returncode == 0, ok.stderr)
    check("hook: blocked call exits 2 with a reason", bad.returncode == 2 and "Blocked" in bad.stderr, bad.stderr)
    broken = subprocess.run(base[:-2] + ["--projects", str(tmp / "missing.yaml")], input="{}", capture_output=True, text=True)
    check("hook: fails closed when config is missing", broken.returncode == 2)


# ---------- git flow ----------

FAKE_CLAUDE = r'''
import json, os, sys
from pathlib import Path
sys.stdin.read()
mode = os.environ.get("FAKE_CLAUDE_MODE", "edit")
args = sys.argv[1:]
settings = args[args.index("--settings") + 1] if "--settings" in args else ""
Path(os.environ["FAKE_LOG"]).write_text(json.dumps({"args": args, "settings": open(settings).read() if settings else ""}))
if mode == "edit":
    Path("app.txt").write_text("fixed\n")
elif mode == "protected":
    Path("vercel.json").write_text("{}\n")
elif mode == "nothing":
    pass
print(json.dumps({"result": "שיניתי את app.txt.\n\napp.txt", "is_error": False}))
'''

FAKE_GH = r'''
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_GH_LOG"], "a") as f:
    f.write(json.dumps(args) + "\n")
if args[:2] == ["pr", "create"]:
    print("https://github.com/demo/demo/pull/7")
elif args[:1] == ["api"] and "statuses" in args[1]:
    print(json.dumps([{"state": "success", "environment_url": "https://demo-git-branch.vercel.app"}]))
elif args[:1] == ["api"]:
    print(json.dumps([{"id": 1}]))
'''


def make_fake(bin_dir, name, code):
    script = bin_dir / f"{name}_fake.py"
    script.write_text(code, encoding="utf-8")
    if os.name == "nt":
        (bin_dir / f"{name}.cmd").write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        target = bin_dir / name
        target.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        target.chmod(0o755)


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


class FakeRouter:
    models = {"claude-sonnet": {"provider": "claude", "id": "claude-sonnet-5-5"}}


def flow_tests(tmp):
    remote = tmp / "remote.git"
    work = tmp / "work"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(remote)], check=True, capture_output=True)
    subprocess.run(["git", "clone", str(remote), str(work)], check=True, capture_output=True)
    git(work, "config", "user.email", "t@t")
    git(work, "config", "user.name", "t")
    (work / "app.txt").write_text("broken\n")
    git(work, "add", "-A")
    git(work, "commit", "-m", "init")
    git(work, "push", "-u", "origin", "main")

    bin_dir = tmp / "bin"
    bin_dir.mkdir()
    make_fake(bin_dir, "claude", FAKE_CLAUDE)
    make_fake(bin_dir, "gh", FAKE_GH)
    os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ["PATH"]
    os.environ["FAKE_LOG"] = str(tmp / "claude.json")
    os.environ["FAKE_GH_LOG"] = str(tmp / "gh.log")

    old_jobs = builder.JOBS_DIR
    builder.JOBS_DIR = tmp / "jobs"
    builder.PREVIEW_POLL_SECONDS = 0
    projects = {"demo": {"name": "Demo", "path": str(work), "repo": "demo/demo", "main": "main", "vercel": True,
                         "commands": ["git status"], "protected": ["vercel.json"]}}
    steps = []
    try:
        os.environ["FAKE_CLAUDE_MODE"] = "edit"
        job = builder.BuildJob(FakeRouter(), "demo", "fix the app", projects=projects, policy=POLICY,
                               on_step=lambda *a, **k: steps.append(a[:2]))
        result = job.run()
        check("flow: job reaches approval", result.ok and result.status == "awaiting_approval", result.summary)
        check("flow: branch has the agents/ prefix", result.branch.startswith("agents/"), result.branch)
        remote_branches = git(remote, "branch", "--list")
        check("flow: branch pushed to the remote", result.branch in remote_branches, remote_branches)
        check("flow: main on the remote untouched", git(remote, "show", "main:app.txt") == "broken")
        check("flow: working copy back on main", git(work, "rev-parse", "--abbrev-ref", "HEAD") == "main")
        check("flow: PR url captured", result.pr_url.endswith("/pull/7"), result.pr_url)
        check("flow: preview url captured", result.preview_url.startswith("https://demo-git"), result.preview_url)
        sent = json.loads((tmp / "claude.json").read_text())
        args = sent["args"]
        check("flow: builder runs with acceptEdits", "acceptEdits" in args)
        check("flow: guard hook passed in settings", "guard.py" in sent["settings"] and "PreToolUse" in sent["settings"])
        check("flow: Task tool disallowed", "Task" in args[args.index("--disallowedTools") + 1])
        check("flow: job saved as pending", result.job_id in [j["job_id"] for j in builder.pending_jobs()])

        builder.approve(result.job_id, projects=projects)
        gh_calls = (tmp / "gh.log").read_text()
        check("approve: merges through gh", '"merge"' in gh_calls and "--squash" in gh_calls)
        check("approve: job marked merged", builder.load_job(result.job_id)[0]["status"] == "merged")
        try:
            builder.approve(result.job_id, projects=projects)
            check("approve: cannot approve twice", False)
        except builder.BuildError:
            check("approve: cannot approve twice", True)

        os.environ["FAKE_CLAUDE_MODE"] = "protected"
        bad = builder.BuildJob(FakeRouter(), "demo", "touch config", projects=projects, policy=POLICY).run()
        check("protected: job refused", not bad.ok and "מוגנים" in bad.summary, bad.summary)
        check("protected: nothing pushed", bad.branch not in git(remote, "branch", "--list"))
        check("protected: working copy clean on main",
              git(work, "status", "--porcelain") == "" and git(work, "rev-parse", "--abbrev-ref", "HEAD") == "main")
        check("protected: change saved as a patch", (builder.JOBS_DIR / bad.job_id / "changes.patch").exists())

        os.environ["FAKE_CLAUDE_MODE"] = "nothing"
        empty = builder.BuildJob(FakeRouter(), "demo", "do nothing", projects=projects, policy=POLICY).run()
        check("no changes: job fails cleanly", not empty.ok and "לא שינה" in empty.summary, empty.summary)

        (work / "dirty.txt").write_text("x")
        dirty = builder.BuildJob(FakeRouter(), "demo", "anything", projects=projects, policy=POLICY).run()
        check("dirty repo: refused before touching anything", not dirty.ok and "שלא נשמרו" in dirty.summary,
              dirty.summary)
        check("dirty repo: Ron's file left alone", (work / "dirty.txt").exists())
    finally:
        builder.JOBS_DIR = old_jobs


def main():
    tmp = Path(tempfile.mkdtemp())
    try:
        guard_tests()
        guard_hook_test(tmp)
        flow_tests(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
