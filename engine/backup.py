"""
Daily backup of everything the system learned and decided, so a deleted or broken memory folder is not the end.

What goes in: memory/ (profile, history, decisions, ideas, settings, grants, actions), agents/lessons/,
config/ (without the server password file and secrets), and logs/actions.jsonl.
Where: backups/memory-YYYY-MM-DD.zip in the project folder. The newest KEEP_DAYS zips are kept; older zips
made by this module (and only those) are removed.

The server calls start_daily() once; it backs up at start if today's zip is missing, then checks every hour.
"""

import re
import threading
import time
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKUP_DIR = ROOT / "backups"
KEEP_DAYS = 14
CHECK_EVERY_SECONDS = 3600
SOURCES = [ROOT / "memory", ROOT / "agents" / "lessons", ROOT / "config", ROOT / "logs" / "actions.jsonl"]
SKIP_NAMES = {"server.yaml", "secrets.yaml"}
SKIP_SUFFIXES = {".tmp", ".pyc", ".lock"}
NAME = re.compile(r"^memory-(\d{4}-\d{2}-\d{2})\.zip$")


def _files():
    for source in SOURCES:
        if source.is_file():
            yield source
        elif source.is_dir():
            for path in sorted(source.rglob("*")):
                if path.is_file() and path.name not in SKIP_NAMES and path.suffix not in SKIP_SUFFIXES \
                        and not path.name.startswith(".env"):
                    yield path


def run(today=None):
    """Make today's backup if it does not exist yet. Returns its path, or None when it already existed."""
    today = today or date.today()
    BACKUP_DIR.mkdir(exist_ok=True)
    target = BACKUP_DIR / f"memory-{today.isoformat()}.zip"
    if target.exists():
        return None
    partial = target.with_suffix(".partial")
    with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in _files():
            try:
                archive.write(path, path.relative_to(ROOT).as_posix())
            except OSError:
                continue  # a file being written right now; tomorrow's backup gets it
    partial.replace(target)
    prune()
    return target


def prune():
    """Keep the newest KEEP_DAYS backups made by this module."""
    ours = sorted(p for p in BACKUP_DIR.glob("memory-*.zip") if NAME.match(p.name))
    for old in ours[:-KEEP_DAYS]:
        try:
            old.unlink()
        except OSError:
            pass


def start_daily():
    def loop():
        while True:
            try:
                made = run()
                if made:
                    print(f"Backup saved: {made}")
            except Exception as exc:  # a backup problem must never stop the server
                print(f"Backup failed: {exc}")
            time.sleep(CHECK_EVERY_SECONDS)

    threading.Thread(target=loop, name="daily-backup", daemon=True).start()
