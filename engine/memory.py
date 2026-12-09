"""
Read and write the Markdown memory vault (memory/). Plain files, so Obsidian can open the folder directly.
"""

import hashlib
import re
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MEMORY_DIR = ROOT / "memory"
IDEAS_DIR = MEMORY_DIR / "ideas"
PROFILE_PATH = MEMORY_DIR / "profile.md"
DECISIONS_PATH = MEMORY_DIR / "decisions.md"

FULL_IDEAS_LIMIT_CHARS = 40000
RECENT_IDEAS_WHEN_LARGE = 3
DECISIONS_TAIL_LINES = 40


def _read(path):
    return path.read_text(encoding="utf-8") if path.exists() else ""


def profile():
    return _read(PROFILE_PATH)


def decisions():
    lines = _read(DECISIONS_PATH).splitlines()
    return "\n".join(lines[-DECISIONS_TAIL_LINES:])


def _idea_files():
    IDEAS_DIR.mkdir(parents=True, exist_ok=True)
    return sorted(
        (p for p in IDEAS_DIR.glob("*.md") if not p.name.startswith("_")),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )


def ideas_context():
    files = _idea_files()
    if not files:
        return "(no ideas saved yet)"

    contents = {p.stem: _read(p) for p in files}
    if sum(len(c) for c in contents.values()) <= FULL_IDEAS_LIMIT_CHARS:
        return "\n\n".join(f"### {slug}\n{text}" for slug, text in contents.items())

    index = "\n".join(f"- {slug}: {text.splitlines()[0] if text else ''}" for slug, text in contents.items())
    recent = "\n\n".join(
        f"### {p.stem}\n{contents[p.stem]}" for p in files[:RECENT_IDEAS_WHEN_LARGE]
    )
    return f"Index of all ideas:\n{index}\n\nMost recent ideas in full:\n{recent}"


def template():
    return _read(IDEAS_DIR / "_template.md")


def slugify(raw):
    slug = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")[:60].strip("-")
    if slug:
        return slug
    # Non-English slug: keep a stable, distinct name instead of overwriting one shared file.
    return "idea-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]


def save_idea(slug, content):
    path = IDEAS_DIR / f"{slugify(slug)}.md"
    IDEAS_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(content.strip() + "\n", encoding="utf-8")
    return path


def append_decisions(items):
    if not items:
        return
    today = date.today().isoformat()
    with DECISIONS_PATH.open("a", encoding="utf-8") as f:
        for item in items:
            f.write(f"- {today}: {item.strip()}\n")
