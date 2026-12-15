"""
Conversations saved to disk, so nothing is lost when the server or the computer restarts.

Each place Ron talks (the general chat, a project, a direct chat with one agent) is a (thread, target) pair.
Each pair has one current conversation and any number of earlier ones. A conversation is one JSON file in
memory/conversations/ (so the daily backup includes it) with:
    messages  what the screen shows (Ron's messages, answers, errors, decisions)
    history   the short-term context the agents get: [{"user": ..., "agent": ...}, ...]
"New conversation" keeps the current one in the list and starts an empty one. Deleting is Ron's choice only.
"""

import json
import re
import threading
import uuid
from datetime import datetime

from engine import memory

DIR = memory.MEMORY_DIR / "conversations"
CURRENT_PATH = DIR / "current.json"
MAX_MESSAGES = 600
MAX_HISTORY = 60
TITLE_CHARS = 60
LIST_LIMIT = 50
ID = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _key(thread, target):
    return f"{thread}|{target}"


class Store:
    def __init__(self, directory=None):
        self.dir = directory or DIR
        self.current_path = self.dir / "current.json"
        self._lock = threading.RLock()
        self._open = {}  # (thread, target) -> conversation dict, loaded lazily
        self.dir.mkdir(parents=True, exist_ok=True)
        try:
            self._current = json.loads(self.current_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._current = {}

    # ---------- files ----------

    def _path(self, conv_id):
        return self.dir / f"{conv_id}.json"

    def _read(self, conv_id):
        if not ID.match(str(conv_id)):
            return None
        try:
            data = json.loads(self._path(conv_id).read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, ValueError):
            return None

    def _write(self, conv):
        if not conv["messages"] and not conv["history"]:
            return  # an empty conversation is not worth a file
        conv["updated"] = _now()
        tmp = self._path(conv["id"]).with_suffix(".tmp")
        tmp.write_text(json.dumps(conv, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self._path(conv["id"]))

    def _write_current(self):
        tmp = self.current_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._current, indent=1), encoding="utf-8")
        tmp.replace(self.current_path)

    @staticmethod
    def _new(thread, target):
        conv_id = f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
        return {"id": conv_id, "thread": thread, "target": target, "title": "", "created": _now(),
                "updated": _now(), "messages": [], "history": []}

    # ---------- the current conversation of a (thread, target) ----------

    def current(self, thread, target):
        with self._lock:
            pair = (thread, target)
            if pair not in self._open:
                conv = self._read(self._current.get(_key(thread, target), ""))
                if conv is None or conv.get("thread") != thread or conv.get("target") != target:
                    conv = self._new(thread, target)
                self._open[pair] = conv
            return self._open[pair]

    def _remember(self, conv):
        self._current[_key(conv["thread"], conv["target"])] = conv["id"]
        self._write_current()

    def save(self, thread, target):
        with self._lock:
            conv = self.current(thread, target)
            conv["messages"] = conv["messages"][-MAX_MESSAGES:]
            del conv["history"][:-MAX_HISTORY]
            self._write(conv)
            if conv["messages"] or conv["history"]:
                self._remember(conv)

    def history(self, thread, target):
        """The agents' short-term context. A live list: change it, then call save()."""
        return self.current(thread, target)["history"]

    def messages(self, thread, target):
        with self._lock:
            return [dict(m) for m in self.current(thread, target)["messages"]]

    def add_message(self, message, thread, target):
        with self._lock:
            conv = self.current(thread, target)
            conv["messages"].append(message)
            if not conv["title"] and message.get("kind") == "user":
                conv["title"] = _title(message)
            self.save(thread, target)

    def start_new(self, thread, target):
        """Keeps the current conversation in the list and makes an empty one current."""
        with self._lock:
            self.save(thread, target)
            conv = self._new(thread, target)
            self._open[(thread, target)] = conv
            self._current.pop(_key(thread, target), None)
            self._write_current()
            return conv

    # ---------- earlier conversations ----------

    def list(self, thread, target, limit=LIST_LIMIT):
        current_id = self.current(thread, target)["id"]
        items = []
        for path in sorted(self.dir.glob("*.json"), reverse=True):
            if path.name == "current.json" or not ID.match(path.stem):
                continue
            conv = self._read(path.stem)
            if not conv or conv.get("thread") != thread or conv.get("target") != target:
                continue
            items.append({"id": conv["id"], "title": conv.get("title") or "", "updated": conv.get("updated", ""),
                          "count": sum(1 for m in conv.get("messages", []) if m.get("kind") == "user"),
                          "current": conv["id"] == current_id})
        items.sort(key=lambda c: c["updated"], reverse=True)
        return items[:limit]

    def open(self, conv_id):
        """Makes an earlier conversation the current one of its (thread, target). Returns it, or None."""
        with self._lock:
            conv = self._read(conv_id)
            if conv is None:
                return None
            conv.setdefault("messages", [])
            conv.setdefault("history", [])
            pair = (conv["thread"], conv["target"])
            if pair in self._open:
                self.save(*pair)
            self._open[pair] = conv
            self._remember(conv)
            return conv

    def delete(self, conv_id):
        """Removes one conversation file. If it was current, an empty conversation takes its place."""
        with self._lock:
            conv = self._read(conv_id)
            if conv is None:
                return None
            pair = (conv["thread"], conv["target"])
            if pair in self._open and self._open[pair]["id"] == conv_id:
                self._open[pair] = self._new(*pair)
                self._current.pop(_key(*pair), None)
                self._write_current()
            try:
                self._path(conv_id).unlink()
            except OSError:
                pass
            return conv


def _title(message):
    text = " ".join(str(message.get("text") or "").split())
    if not text and message.get("attachments"):
        text = "📎 " + ", ".join(a.get("name", "") for a in message["attachments"])
    return text[:TITLE_CHARS] + ("…" if len(text) > TITLE_CHARS else "")
