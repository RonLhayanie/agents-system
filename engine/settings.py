"""
Ron's settings, shared by every device: interface language, answer language, and the name agents call him.

Kept in memory/settings.json (personal, not in git).
- tr(he, en): a message from the server in the interface language.
- language_note(): a line added to every prompt that writes to Ron, when answers are set to English.
  The prompts themselves say Hebrew; agent-to-agent talk stays in English either way.
"""

import json
import threading

from engine import memory

SETTINGS_PATH = memory.MEMORY_DIR / "settings.json"
LANGUAGES = ("he", "en")
DEFAULTS = {"ui_language": "he", "answer_language": "he", "display_name": ""}
MAX_NAME_CHARS = 40

_lock = threading.Lock()


class SettingsError(Exception):
    pass


def load():
    data = dict(DEFAULTS)
    try:
        stored = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        if isinstance(stored, dict):
            data.update({k: v for k, v in stored.items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    if data["ui_language"] not in LANGUAGES:
        data["ui_language"] = DEFAULTS["ui_language"]
    if data["answer_language"] not in LANGUAGES:
        data["answer_language"] = DEFAULTS["answer_language"]
    if not isinstance(data["display_name"], str):
        data["display_name"] = ""
    return data


def save(changes):
    if not isinstance(changes, dict):
        raise SettingsError("bad settings")
    with _lock:
        data = load()
        for key in ("ui_language", "answer_language"):
            if key in changes:
                if changes[key] not in LANGUAGES:
                    raise SettingsError(f"unknown language: {changes[key]}")
                data[key] = changes[key]
        if "display_name" in changes:
            name = " ".join(str(changes["display_name"] or "").split())
            if len(name) > MAX_NAME_CHARS:
                raise SettingsError("name too long")
            data["display_name"] = name
        memory.MEMORY_DIR.mkdir(parents=True, exist_ok=True)
        tmp = SETTINGS_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(SETTINGS_PATH)
    return data


def ui_language():
    return load()["ui_language"]


def tr(he, en):
    """A message shown to Ron by the server, in the interface language."""
    return en if ui_language() == "en" else he


def answer_language():
    return load()["answer_language"]


def language_note():
    """Added to every prompt whose output Ron reads. Empty when answers are in Hebrew (the prompts' default)."""
    data = load()
    lines = []
    if data["answer_language"] == "en":
        lines.append("## Answer language\nRon set his answer language to English. Write everything addressed to "
                     "Ron (answers, reports, plans, notes, profile text) in English, even where the instructions "
                     "above say Hebrew. Ron may still write to you in Hebrew.")
    if data["display_name"]:
        lines.append(f"## Name\nRon asks to be called \"{data['display_name']}\".")
    return "\n\n".join(lines)


def with_language(prompt):
    note = language_note()
    return prompt + ("\n\n" + note if note else "")
