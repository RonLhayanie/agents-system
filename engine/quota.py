"""
Quota view.

- Claude Pro: there is no official way to read the remaining subscription quota from a script, so this shows
  what the system itself used (from logs/runs.jsonl) and links to claude.ai/settings/usage for the real numbers.
- Google AI Pro: runs the official `agy usage` command (Antigravity CLI 1.5.22+), read-only, no conversation.
"""

import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta

from engine.providers import IS_WINDOWS
from engine.router import LOG_PATH
from engine.providers import hidden_process_options

CLAUDE_USAGE_URL = "https://claude.ai/settings/usage"
WINDOWS = {"5h": timedelta(hours=5), "7d": timedelta(days=7)}
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def local_usage(now=None):
    """Calls, seconds and failures per model key in the last 5 hours and 7 days, from this system's log."""
    now = now or datetime.now()
    windows = {name: {} for name in WINDOWS}
    last_quota_hit = None

    if LOG_PATH.exists():
        for line in LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                entry = json.loads(line)
                when = datetime.fromisoformat(entry["time"])
            except (ValueError, KeyError, TypeError):
                continue
            if entry.get("quota_exhausted"):
                last_quota_hit = {"time": entry["time"], "model": entry.get("model_key")}
            for name, span in WINDOWS.items():
                if now - when <= span:
                    bucket = windows[name].setdefault(entry.get("model_key") or "?", {"calls": 0, "seconds": 0.0, "failed": 0})
                    bucket["calls"] += 1
                    bucket["seconds"] += float(entry.get("duration") or 0)
                    bucket["failed"] += 0 if entry.get("ok") else 1

    for buckets in windows.values():
        for bucket in buckets.values():
            bucket["seconds"] = round(bucket["seconds"])
    return {"windows": windows, "last_quota_hit": last_quota_hit}


def antigravity_usage(timeout=60):
    agy = shutil.which("agy")
    if agy is None:
        return {"ok": False, "text": "agy was not found on PATH."}
    try:
        proc = subprocess.run(
            [agy, "usage"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            **hidden_process_options(),
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "text": "agy usage did not answer in time."}

    text = ANSI.sub("", (proc.stdout or "").strip() or (proc.stderr or "").strip())
    if proc.returncode != 0:
        return {
            "ok": False,
            "text": text[:2000],
            "hint": "Needs Antigravity CLI 1.5.22 or newer. Update with: agy update",
        }
    return {"ok": True, "text": text[:4000]}


def snapshot():
    return {
        "local": local_usage(),
        "antigravity": antigravity_usage(),
        "claude_usage_url": CLAUDE_USAGE_URL,
        "checked_at": datetime.now().isoformat(timespec="seconds"),
    }
