"""
Lets Claude run the project's own test scripts on this PC while Ron is away.

Start it in PowerShell from the project folder and leave the window open:
    python overnight_runner.py

How it works:
- Claude drops a job file into runner/queue/ (through the Claude desktop app's folder access).
- This script runs it only if the command is allowed (see is_allowed), inside this folder, with a timeout.
- The output is written to runner/results/<job id>.json and the job file is removed.

Allowed: "python <script>.py [args]" where the script is one of ALLOWED_SCRIPTS below and args are simple words.
New scripts are NOT runnable until Ron adds them to ALLOWED_SCRIPTS himself and restarts the runner.
Anything else is rejected and reported. Stop at any time with Ctrl+C.
"""

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
QUEUE = ROOT / "runner" / "queue"
RESULTS = ROOT / "runner" / "results"
POLL_SECONDS = 5
JOB_TIMEOUT_SECONDS = 1800
ALLOWED_SCRIPTS = {
    "check_engines.py",
    "cli.py",
    "run_evals.py",
    "tests/test_env.py",
    "tests/test_engine.py",
    "tests/test_orchestrator.py",
    "tests/test_backend.py",
    "tests/test_window.py",
    "tests/test_web.py",
    "tests/test_stream.py",
    "tests/test_phone.py",
    "tests/test_builder.py",
}
ARG_PATTERN = re.compile(r"^[A-Za-z0-9_.\-]+$")


def is_allowed(cmd):
    if not isinstance(cmd, list) or len(cmd) < 2 or cmd[0] != "python":
        return False, "command must be ['python', '<script>.py', ...]"
    script = cmd[1]
    if script not in ALLOWED_SCRIPTS or not (ROOT / script).is_file():
        return False, f"script '{script}' is not an allowed file in this folder"
    for arg in cmd[2:]:
        if not ARG_PATTERN.match(str(arg)):
            return False, f"argument '{arg}' is not allowed"
    return True, ""


def run_job(path):
    job_id = path.stem
    try:
        job = json.loads(path.read_text(encoding="utf-8"))
        cmd = job.get("cmd") if isinstance(job, dict) else None
    except (ValueError, OSError) as exc:
        return job_id, {"ok": False, "error": f"bad job file: {exc}"}

    allowed, reason = is_allowed(cmd)
    if not allowed:
        return job_id, {"ok": False, "cmd": cmd, "error": f"rejected: {reason}"}

    start = time.time()
    try:
        proc = subprocess.run(
            [sys.executable] + cmd[1:],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=JOB_TIMEOUT_SECONDS,
            stdin=subprocess.DEVNULL,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        return job_id, {
            "ok": proc.returncode == 0,
            "cmd": cmd,
            "exit_code": proc.returncode,
            "stdout": proc.stdout[-50000:],
            "stderr": proc.stderr[-20000:],
            "seconds": round(time.time() - start, 1),
        }
    except subprocess.TimeoutExpired:
        return job_id, {"ok": False, "cmd": cmd, "error": f"timeout after {JOB_TIMEOUT_SECONDS}s"}


def main():
    QUEUE.mkdir(parents=True, exist_ok=True)
    RESULTS.mkdir(parents=True, exist_ok=True)
    print(f"Runner watching {QUEUE}. Ctrl+C to stop.")
    (ROOT / "runner" / "heartbeat.txt").write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")

    while True:
        # Writers create <id>.tmp and rename it to <id>.json, so half-written jobs are never picked up.
        for path in sorted(QUEUE.glob("*.json")):
            print(f"{datetime.now():%H:%M:%S} running {path.name}")
            try:
                job_id, result = run_job(path)
            except Exception as exc:
                job_id, result = path.stem, {"ok": False, "error": f"runner error: {exc!r}"}
            result["finished"] = datetime.now().isoformat(timespec="seconds")
            (RESULTS / f"{job_id}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
            path.unlink(missing_ok=True)
            print(f"{datetime.now():%H:%M:%S} done {job_id}: {'ok' if result.get('ok') else 'failed'}")
        (ROOT / "runner" / "heartbeat.txt").write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
