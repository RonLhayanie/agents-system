"""
Tests the web server and the phone UI with a fake engine (no model calls, no quota used).

    python tests\test_phone.py

Needs: pip install playwright && python -m playwright install chromium
"""

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))

import json
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from engine.web_server import AppServer, save_password

PASSWORD = "test-password-123"
PORT = 8799
BASE = f"http://127.0.0.1:{PORT}"
SHOTS = _Path(__file__).resolve().parent.parent / "logs" / "test_phone"

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))


LONG_TEXT = ("כדאי לקחת את הפרויקט, במחיר 4,500 ש\"ח ולא פחות, כי הוא מוסיף תיק עבודות בתחום שאין לך עדיין.\n\n"
             "### למה כן\n- הלקוח משלם בזמן ויש לו עוד שני פרויקטים\n- הטכנולוגיה מוכרת לך, Next.js ו-Supabase\n\n"
             "### מחירים בשוק\n| סוג | טווח | חומרה |\n|---|---|---|\n| פרילנסר מתחיל, בדרך כלל בלי חוזה מסודר ובלי תקופת אחריות אחרי העלייה לאוויר | 2,500-4,000 | גבוהה |\n| סטודיו | 8,000-15,000 | בינונית |\n\n"
             "### מה לבקש בחוזה\n1. מקדמה של 40%\n2. שני סבבי תיקונים בלבד\n3. תוספת על כל שינוי מעבר לזה")


class FakeBackend:
    """Mimics engine.app_backend.Backend: records messages and emits the same events."""

    def __init__(self, emit):
        self.emit = emit
        self._log = []
        self.busy = False
        self.pending = set()
        self.uploads = {}
        self.last_files = []
        self.settings = {"ui_language": "he", "answer_language": "he", "display_name": ""}
        self.profile = {"answers": {}, "done": True, "skipped": False, "markdown": "# Ron\n\n## Who\n- Developer"}

    def state(self):
        return {"agents": ["secretary", "strategist", "critic", "researcher", "builder", "qa"],
                "targets": ["manager", "secretary", "strategist", "critic", "researcher", "builder", "qa"],
                "models": ["auto", "claude-opus"], "agent_models": {}, "busy": self.busy,
                "claude_usage_url": "https://claude.ai/settings/usage", "pending_jobs": sorted(self.pending),
                "projects": [{"id": "coach-app", "name": "המאמן שלך", "url": "https://ron-coach.vercel.app",
                              "repo": "RonLhayanie/Coach", "pending": len(self.pending),
                              "last": {"status": "awaiting_approval", "task": "fix demo", "updated": "",
                                       "pr_url": "https://github.com/x/y/pull/1", "preview_url": "https://preview"}
                              if self.pending else None}],
                "profile": {"done": self.profile["done"], "skipped": self.profile["skipped"]},
                "settings": dict(self.settings)}

    def _proposals(self, text, speaker):
        if "מייל" not in (text or ""):
            return []
        action = {"id": "act-1", "agent": speaker, "connector": "Gmail", "tool": "send_message",
                  "label": "שליחת מייל", "summary": "מייל לליה עם הסיכום", "status": "pending", "result": "",
                  "details": {"to": "leah@example.com", "subject": "Summary", "body": "היי ליה,\nהנה הסיכום."}}
        self.actions = {"act-1": action}
        self.action_entries = [{"time": "2026-12-12T19:00:00", "kind": "proposed", "agent": speaker,
                                "connector": "Gmail", "summary": action["summary"]}]
        return [dict(action)]

    def action_decide(self, action_id, approve):
        action = getattr(self, "actions", {}).get(action_id)
        if not action or action["status"] != "pending":
            return 409, {"error": "already decided"}
        if not approve:
            action.update(status="cancelled")
            self.emit("action", dict(action))
            return 200, dict(action)
        action.update(status="running")
        self.action_entries.insert(0, {"time": "2026-12-12T19:01:00", "kind": "approved", "agent": action["agent"],
                                       "connector": "Gmail", "summary": action["summary"]})

        def finish():
            time.sleep(0.4)
            action.update(status="done", result="המייל נשלח בהצלחה ל-leah@example.com",
                          link="https://mail.google.com/mail/?authuser=x#all/thread-f:1")
            self.action_entries.insert(0, {"time": "2026-12-12T19:01:05", "kind": "done", "agent": action["agent"],
                                           "connector": "Gmail", "summary": action["summary"], "result": action["result"]})
            self.emit("action", dict(action))
        threading.Thread(target=finish, daemon=True).start()
        return 200, dict(action)

    def new_conversation(self, thread, target):
        thread, target = thread or "general", target or "manager"
        mine = [m for m in self._log if m.get("thread", "general") == thread and m.get("target", "manager") == target]
        if mine:
            title = next((m["text"] for m in mine if m["kind"] == "user"), "")
            self.archive = getattr(self, "archive", [])
            self.archive.insert(0, {"id": f"20261212-23000{len(self.archive)}-abcdef", "thread": thread,
                                    "target": target, "title": title[:60], "messages": mine})
        self._log = [m for m in self._log if m not in mine]
        self.emit("conversation_cleared", {"thread": thread, "target": target})
        return 200, {"ok": True}

    def conversations_call(self, action, data):
        archive = getattr(self, "archive", [])
        if action == "list":
            thread, target = data.get("thread") or "general", data.get("target") or "manager"
            items = [{"id": c["id"], "title": c["title"], "updated": "2026-12-12T22:00:00", "count": 1, "current": False}
                     for c in archive if c["thread"] == thread and c["target"] == target]
            if any(m.get("thread", "general") == thread and m.get("target", "manager") == target for m in self._log):
                items.insert(0, {"id": "20261212-235900-000000", "title": "current", "updated": "2026-12-12T23:59:00",
                                 "count": 1, "current": True})
            return 200, {"conversations": items}
        conv = next((c for c in archive if c["id"] == data.get("id")), None)
        if conv is None:
            return 404, {"error": "not found"}
        if action == "open":
            self.new_conversation(conv["thread"], conv["target"])
            archive.remove(conv)
            self._log.extend(conv["messages"])
            return 200, {"thread": conv["thread"], "target": conv["target"], "messages": conv["messages"]}
        archive.remove(conv)
        return 200, {"ok": True}

    def action_log(self):
        return {"entries": list(getattr(self, "action_entries", []))}

    def connectors_call(self, action, data):
        if not hasattr(self, "grants"):
            self.grants = {"Gmail": []}
            self.checked = ""
        if action == "refresh":
            self.checked = "2026-12-12T18:30:00"
        elif action == "grant":
            agents = set(self.grants.get(data["name"], []))
            (agents.add if data.get("allowed") else agents.discard)(data["agent"])
            self.grants[data["name"]] = sorted(agents)
        rows = [{"name": "Gmail", "status": "connected", "supported": True,
                 "about": ["קריאה וחיפוש במיילים ובטיוטות", "Read and search emails and drafts"],
                 "agents": self.grants["Gmail"]},
                {"name": "Claude Docs", "status": "connected", "supported": False, "about": None, "agents": []}]
        return 200, {"connectors": rows, "checked_at": self.checked, "agents": ["secretary", "strategist", "critic", "researcher"]}

    def save_settings(self, changes):
        for key in ("ui_language", "answer_language"):
            if key in changes:
                if changes[key] not in ("he", "en"):
                    return 400, {"error": "bad language"}
                self.settings[key] = changes[key]
        if "display_name" in changes:
            self.settings["display_name"] = str(changes["display_name"])[:40]
        self.emit("settings", dict(self.settings))
        return 200, dict(self.settings)

    def profile_call(self, action, data):
        pr = self.profile
        if action == "get":
            return 200, {"answers": pr["answers"], "done": pr["done"], "skipped": pr["skipped"],
                         "document_name": "", "document_chars": 0, "markdown": pr["markdown"]}
        if action == "answers":
            pr["answers"] = data.get("answers") or {}
            return 200, {"saved": True}
        if action == "skip":
            pr["skipped"] = True
            return 200, {"saved": True}
        if action == "compose":
            who = (pr["answers"].get("who") or {}).get("name", "?")
            projects = (pr["answers"].get("portfolio") or {}).get("projects") or []
            md = f"# {who}\n\n## Portfolio and past work\n" + "\n".join(f"- {x.get('name')}" for x in projects)
            return 200, {"markdown": md, "model": "fake", "portfolio_read": False, "portfolio_url": ""}
        if action == "save":
            pr["markdown"] = data.get("markdown", "")
            pr["done"] = True
            return 200, {"saved": True}
        if action == "add":
            pr["markdown"] += "\n- " + data.get("fact", "")
            return 200, {"added": True}
        return 404, {"error": "not found"}

    def messages(self, thread=None, target=None):
        thread = thread or "general"
        target = target or "manager"
        return [m for m in self._log if m.get("thread", "general") == thread and m.get("target", "manager") == target]

    def quota(self):
        return {"local": {"windows": {"5h": {}, "7d": {}}, "last_quota_hit": None},
                "antigravity": {"text": "fake", "hint": ""}, "checked_at": "2026-12-09T16:00:00"}

    def upload(self, name, data_b64):
        from engine import documents
        try:
            text = documents.read_upload(name, data_b64)
        except documents.DocumentError as exc:
            return 400, {"error": str(exc)}
        upload_id = "u" + str(len(self.uploads))
        self.uploads[upload_id] = {"name": name, "text": text}
        return 200, {"id": upload_id, "name": name, "chars": len(text), "cut": False}

    def send(self, text, target="manager", model="auto", project=None, attachments=None):
        if self.busy:
            return {"accepted": False, "reason": "busy"}
        self.busy = True
        self.thread = project or "general"
        self.target = target or "manager"
        files = [self.uploads.pop(i) for i in (attachments or []) if i in self.uploads]
        self.last_files = files
        message = {"kind": "user", "text": text or "תקרא את הקובץ המצורף", "target": self.target,
                   "thread": self.thread, "attachments": [{"name": f["name"], "chars": len(f["text"])} for f in files]}
        self._log.append(message)
        self.emit("user_message", message)
        threading.Thread(target=self._run, args=(text,), daemon=True).start()
        return {"accepted": True}

    def decide(self, job_id, approve):
        if job_id not in self.pending:
            return {"accepted": False, "reason": "unknown job"}
        self.pending.discard(job_id)
        payload = {"job_id": job_id, "status": "merged" if approve else "rejected",
                   "message": "אושר ומוזג ל-main." if approve else "נדחה."}
        payload["thread"] = "general"
        self._log.append({"kind": "decision", **payload})
        self.emit("decision", payload)
        return {"accepted": True}

    def _run(self, text):
        if self.target != "manager":
            return self._run_direct(text)
        self.emit("turn_started", {"target": "manager"})
        self.emit("step", {"agent": "manager", "role": "routing", "model": "gemini-fast", "duration": 0,
                           "ok": True, "note": "", "phase": "start"})
        time.sleep(0.3)
        self.emit("step", {"agent": "manager", "role": "routing", "model": "gemini-fast", "duration": 0.3,
                           "ok": True, "note": "", "phase": "done"})
        self.emit("step", {"agent": "strategist", "role": "lead", "model": "", "duration": 0,
                           "ok": True, "note": "", "phase": "start"})
        self.emit("step", {"agent": "researcher", "role": "consulted by strategist", "model": "", "duration": 0,
                           "ok": True, "note": "", "phase": "start"})
        self.emit("draft", {"agent": "strategist", "text": "טיוטה..."})
        time.sleep(0.3)
        answer = {"kind": "answer", "speaker": "strategist", "model": "claude-opus",
                  "text": LONG_TEXT if "תמחור" in text else "**תשובה** ל: " + text, "saved_ideas": ["pricing.md"] if "תמחור" in text else [],
                  "decisions": ["2026-12-13: Price at 4,500", "2026-12-13: 40% advance"] if "תמחור" in text else [], "lessons": [], "warning": "",
                  "approval": None, "thread": self.thread, "actions": self._proposals(text, "strategist")}
        if text.startswith("/build"):
            self.pending.add("demo-1")
            answer.update(speaker="builder", model="claude-sonnet", text="## הבונה סיים",
                          approval={"job_id": "demo-1", "pr_url": "https://github.com/x/y/pull/1",
                                    "preview_url": "https://preview", "project": "Demo"})
        self._log.append(answer)
        self.emit("answer", {k: v for k, v in answer.items() if k != "kind"})
        self.busy = False
        self.emit("turn_finished", {})

    def _run_direct(self, text):
        who, thread = self.target, self.thread
        self.emit("turn_started", {"target": who, "thread": thread})
        self.emit("step", {"agent": who, "role": "direct", "model": "", "duration": 0, "ok": True, "note": "",
                           "phase": "start", "thread": thread, "target": who})
        self.emit("draft", {"agent": who, "text": "חושב...", "thread": thread, "target": who})
        time.sleep(0.3)
        answer = {"kind": "answer", "speaker": who, "model": "claude-sonnet", "text": LONG_TEXT if "תמחור" in text else "ישירות ממני: " + text,
                  "profile_facts": ["Finished the Swipify app for family use"],
                  "saved_ideas": ["pricing.md"] if "תמחור" in text else [],
                  "decisions": ["2026-12-13: Price at 4,500", "2026-12-13: 40% advance"] if "תמחור" in text else [],
                  "lessons": [], "warning": "", "approval": None,
                  "thread": thread, "target": who, "actions": self._proposals(text, who)}
        self._log.append(answer)
        self.emit("answer", {k: v for k, v in answer.items() if k != "kind"})
        self.busy = False
        self.emit("turn_finished", {"thread": thread, "target": who})


def request(method, path, body=None, cookie=None, content_type="application/json"):
    data = json.dumps(body).encode() if isinstance(body, dict) else body
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", content_type)
    if cookie:
        req.add_header("Cookie", cookie)

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    opener = urllib.request.build_opener(NoRedirect)
    try:
        resp = opener.open(req, timeout=5)
        return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def api_tests(server):
    status, _, _ = request("GET", "/api/state")
    check("api refuses without login", status == 401)

    status, _, _ = request("GET", "/../config/server.yaml")
    check("static path traversal blocked", status == 404)
    status, _, _ = request("GET", "/%2e%2e/engine/web_server.py")
    check("encoded traversal blocked", status == 404)

    status, _, _ = request("POST", "/api/login", {"password": "wrong"})
    check("wrong password rejected", status == 401)

    status, headers, _ = request("POST", "/api/login", {"password": PASSWORD})
    cookie = (headers.get("Set-Cookie") or "").split(";")[0]
    check("right password gives a cookie", status == 200 and cookie.startswith("agents_session="))
    check("cookie is HttpOnly and SameSite=Strict",
          "HttpOnly" in headers.get("Set-Cookie", "") and "SameSite=Strict" in headers.get("Set-Cookie", ""))

    status, _, body = request("GET", "/api/state", cookie=cookie)
    check("state with cookie", status == 200 and "targets" in json.loads(body))

    status, _, _ = request("POST", "/api/send", b"text=hi", cookie=cookie, content_type="application/x-www-form-urlencoded")
    check("form POST refused (CSRF guard)", status == 400)

    status, _, _ = request("GET", "/api/launch?k=wrong")
    check("bad launch key refused", status == 403)
    status, headers, _ = request("GET", "/api/launch?k=" + server.launch_key)
    check("launch key logs the desktop in", status == 302 and "agents_session=" in headers.get("Set-Cookie", ""))

    for _ in range(6):
        status, _, _ = request("POST", "/api/login", {"password": "wrong"})
    check("login rate limit", status == 429)
    return cookie


def ui_tests(cookie_value):
    from playwright.sync_api import sync_playwright

    SHOTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        phone = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                                    device_scale_factor=2)
        page = phone.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE + "/")
        page.wait_for_selector("#login-panel:not(.hidden)", timeout=5000)
        page.screenshot(path=str(SHOTS / "1-login.png"))
        check("phone shows login", page.is_visible("#password"))

        page.fill("#password", "nope")
        page.click("#login-form button")
        page.wait_for_function("document.getElementById('login-error').textContent.length > 0", timeout=5000)
        text = page.inner_text("#login-error")
        check("phone shows rate-limit or wrong-password error", "סיסמה" in text or "ניסיונות" in text, text)

        # the rate limit from api_tests is active, so log in with the cookie the API test got
        name, value = cookie_value.split("=", 1)
        phone.add_cookies([{"name": name, "value": value, "url": BASE}])
        page.goto(BASE + "/")
        page.wait_for_function("window.__ready === true", timeout=5000)
        check("phone loads after login", page.is_hidden("#login-panel"))
        check("memory button hidden on phone", page.is_hidden("#open-memory"))
        check("team pane hidden on phone until its tab is opened",
              page.evaluate("getComputedStyle(document.getElementById('side')).display") == "none")
        check("projects listed", "המאמן שלך" in page.inner_text("#project-list"))
        page.screenshot(path=str(SHOTS / "2-phone-empty.png"))

        # second device (desktop) sees what the phone sends
        desk = browser.new_context(viewport={"width": 1366, "height": 850})
        desk.add_cookies([{"name": name, "value": value, "url": BASE}])
        dpage = desk.new_page()
        dpage.goto(BASE + "/")
        dpage.wait_for_function("window.__ready === true", timeout=5000)

        page.fill("#input", "בדיקה מהטלפון")
        page.click("#send")
        page.wait_for_selector(".msg.agent.typed", timeout=8000)
        dpage.wait_for_selector(".msg.agent.typed", timeout=8000)
        check("answer typed out letter by letter (draft continued in place)", page.locator(".caret").count() == 0)
        check("phone gets the answer", "בדיקה מהטלפון" in page.inner_text(".msg.agent.typed .bubble"))
        check("desktop sees the phone's message", "בדיקה מהטלפון" in dpage.inner_text(".msg.user .bubble"))
        check("one user message each (no duplicates)",
              page.locator(".msg.user").count() == 1 and dpage.locator(".msg.user").count() == 1)
        page.wait_for_selector("#status.hidden", state="attached", timeout=5000)
        page.screenshot(path=str(SHOTS / "3-phone-answer.png"))

        check("agents talking to each other shown in the chat", page.locator(".whisper").count() >= 1)
        page.click(".tabbar button[data-pane=team]")
        page.wait_for_timeout(400)
        check("team pane opens from the tab bar", page.is_visible("#map"))
        page.screenshot(path=str(SHOTS / "4-phone-map.png"))
        page.click(".tabbar button[data-pane=projects]")
        page.wait_for_timeout(200)
        page.screenshot(path=str(SHOTS / "4b-phone-projects.png"))
        page.click(".tabbar button[data-pane=chat]")
        page.wait_for_timeout(200)

        fresh = phone.new_page()
        fresh.goto(BASE + "/")
        fresh.wait_for_function("window.__ready === true", timeout=5000)
        check("history replays on a new page", fresh.locator(".msg.agent").count() >= 1)

        page.fill("#input", "/build fix demo")
        page.click("#send")
        page.wait_for_selector(".approval .approve", timeout=8000)
        check("approval buttons shown for a builder result", page.locator(".approval .approve").count() == 1)
        page.screenshot(path=str(SHOTS / "6-phone-approval.png"))
        page.click(".approval .approve")
        check("first tap only arms the button", "בטוח" in page.inner_text(".approval .approve"))
        page.click(".approval .approve")
        page.wait_for_selector(".approval:not(:has(.approval-buttons))", timeout=5000)
        check("second tap decides; buttons removed", "אושר" in page.inner_text(".approval .approval-title"))
        dpage.wait_for_selector(".approval:not(:has(.approval-buttons))", timeout=5000)
        check("desktop sees the decision too", dpage.locator(".approval .approve").count() == 0)
        again = phone.new_page()
        again.goto(BASE + "/")
        again.wait_for_function("window.__ready === true", timeout=5000)
        check("reload shows no buttons for a decided job", again.locator(".approval .approve").count() == 0)

        # project focus: its own conversation thread
        dpage.click("#project-list .project")
        dpage.wait_for_selector("#focus:not(.hidden)", timeout=3000)
        try:
            dpage.wait_for_function("document.querySelectorAll('.msg').length === 0", timeout=4000)
        except Exception:
            pass
        check("project click opens its own conversation", "המאמן שלך" in dpage.inner_text("#focus-name")
              and dpage.locator(".msg").count() == 0)
        dpage.fill("#input", "תוסיף כותרות לקוביות")
        dpage.click("#send")
        dpage.wait_for_selector(".msg.agent.typed", timeout=8000)
        check("message in the project thread", "תוסיף כותרות" in dpage.inner_text(".msg.user .bubble"))
        page.wait_for_function("!document.querySelector('#thread-general .unread') || true", timeout=2000)
        check("general thread does not show the project message",
              all("תוסיף כותרות" not in t for t in page.locator(".msg.user .bubble").all_inner_texts()))
        dpage.screenshot(path=str(SHOTS / "7-desktop-project.png"))
        dpage.click("#focus-close")
        dpage.wait_for_selector("#focus.hidden", state="attached", timeout=3000)
        try:
            dpage.wait_for_function("Array.from(document.querySelectorAll('.msg.user .bubble'))"
                                    ".some(b => b.textContent.includes('בדיקה מהטלפון'))", timeout=4000)
        except Exception:
            pass
        check("back to the general conversation", any("בדיקה מהטלפון" in t for t in dpage.locator(".msg.user .bubble").all_inner_texts()))

        # talking to one agent directly, from the map
        dpage.hover('#map .node[data-agent="builder"]')
        dpage.wait_for_selector("#agent-card:not(.hidden)", timeout=2000)
        card_text = dpage.inner_text("#agent-card")
        check("hover card shows the agent's name and role", "בונה" in card_text and "PR" in card_text, card_text)
        dpage.wait_for_timeout(300)
        dpage.screenshot(path=str(SHOTS / "8-desktop-hover.png"))
        dpage.click('#map .node[data-agent="builder"]', force=True)
        dpage.wait_for_function("document.getElementById('talk-name').textContent === 'בונה'", timeout=3000)
        dpage.wait_for_timeout(700)
        check("click on an agent opens a direct conversation", dpage.is_visible("#talk-back")
              and dpage.locator(".direct-empty").count() == 1)
        check("the agent is marked on the map",
              dpage.get_attribute('#map .node[data-agent="builder"]', "data-talking") is not None)
        check("flight animation cleaned up", dpage.locator(".ghost").count() == 0)
        dpage.screenshot(path=str(SHOTS / "9-desktop-direct-empty.png"))
        dpage.fill("#input", "מה הכי שבור בקוד?")
        dpage.click("#send")
        dpage.wait_for_selector(".msg.agent.typed", timeout=8000)
        check("direct answer comes from the agent", "ישירות ממני" in dpage.inner_text(".msg.agent.typed .bubble")
              and "בונה" in dpage.inner_text(".msg.agent.typed .who"))
        dpage.screenshot(path=str(SHOTS / "10-desktop-direct.png"))
        check("the other device marks the builder as having news",
              page.get_attribute('#map .node[data-agent="builder"]', "data-unread") is not None)
        dpage.click("#talk-back")
        dpage.wait_for_function("document.getElementById('talk-name').textContent === 'הצוות'", timeout=3000)
        dpage.wait_for_timeout(500)
        texts = dpage.locator(".msg.user .bubble").all_inner_texts()
        check("back to the team: the team conversation, without the direct one",
              any("בדיקה מהטלפון" in t for t in texts) and all("הכי שבור" not in t for t in texts))
        dpage.click('#map .node[data-agent="builder"]', force=True)
        dpage.wait_for_function("document.getElementById('talk-name').textContent === 'בונה'", timeout=3000)
        dpage.wait_for_timeout(500)
        check("the direct conversation is still there when you come back",
              any("הכי שבור" in t for t in dpage.locator(".msg.user .bubble").all_inner_texts()))
        dpage.click("#talk-back")
        dpage.wait_for_timeout(500)

        # phone: first tap shows the card, second tap opens the conversation
        page.click(".tabbar button[data-pane=team]")
        page.wait_for_timeout(300)
        page.tap('#map .node[data-agent="researcher"]', force=True)
        page.wait_for_selector("#agent-card:not(.hidden)", timeout=2000)
        check("phone: first tap shows the card", "חוקר" in page.inner_text("#agent-card")
              and page.evaluate("document.body.dataset.pane") == "team")
        page.wait_for_timeout(300)
        page.screenshot(path=str(SHOTS / "11-phone-card.png"))
        page.tap('#map .node[data-agent="researcher"]', force=True)
        page.wait_for_function("document.getElementById('talk-name').textContent === 'חוקר'", timeout=3000)
        page.wait_for_timeout(700)
        check("phone: second tap opens the conversation", page.evaluate("document.body.dataset.pane") == "chat")
        page.screenshot(path=str(SHOTS / "12-phone-direct.png"))
        page.click("#talk-back")
        page.wait_for_timeout(500)

        # mixed Hebrew and English, and tables
        fixed = dpage.evaluate("""() => {
            const d = document.createElement('div');
            Markdown.renderInto(d, 'לאתר ב-5–6 עמודים, WordPress, מחיר 1,000–2,500 ₪');
            return Array.from(d.querySelectorAll('.ltr')).map(s => s.textContent);
        }""")
        check("English and number runs are isolated", "WordPress" in fixed and "1,000–2,500" in fixed, str(fixed))
        table = dpage.evaluate("Markdown.render('| א | ב |\\n|---|---|\\n| 1 | 2 |')")
        check("tables render", "<table" in table and "<td" in table, table[:80])

        # profile suggestions under an answer
        dpage.click('#map .node[data-agent="builder"]', force=True)
        dpage.wait_for_function("document.getElementById('talk-name').textContent === 'בונה'", timeout=3000)
        dpage.wait_for_timeout(500)
        dpage.fill("#input", "סיימתי את Swipify")
        dpage.click("#send")
        dpage.wait_for_selector(".msg.agent.typed .profile-facts", timeout=8000)
        dpage.click(".profile-facts .fact button")
        dpage.wait_for_selector(".profile-facts .fact.added", timeout=3000)
        check("a suggested fact is added to the profile only on click", "Swipify" in server_backend().profile["markdown"])
        dpage.click("#talk-back")
        dpage.wait_for_timeout(500)

        # onboarding opens by itself while the profile is not done, and walks through the steps
        server_backend().profile.update(done=False, skipped=False)
        ob = desk.new_page()
        ob.on("pageerror", lambda e: errors.append(str(e)))
        ob.goto(BASE + "/")
        ob.wait_for_selector("#onboarding:not(.hidden) .ob-body", timeout=5000)
        check("onboarding opens on first run", "מי אתה" in ob.inner_text(".ob-body h2"))
        ob.fill(".ob-body input >> nth=0", "רון")
        ob.screenshot(path=str(SHOTS / "13-onboarding-step1.png"))
        ob.click(".ob-nav .primary")
        ob.click(".ob-nav .primary")
        check("step 3 is the portfolio", "תיק עבודות" in ob.inner_text(".ob-body h2"))
        ob.click(".ob-add")
        ob.fill(".ob-project input >> nth=0", "Poker Bank")
        ob.screenshot(path=str(SHOTS / "14-onboarding-portfolio.png"))
        ob.wait_for_timeout(800)
        check("answers are saved while typing",
              server_backend().profile["answers"].get("portfolio", {}).get("projects", [{}])[0].get("name") == "Poker Bank")
        ob.click(".ob-steps li:last-child button")
        ob.wait_for_selector(".ob-preview", timeout=5000)
        check("summary builds a profile for review", "Poker Bank" in ob.inner_text(".ob-preview"))
        ob.screenshot(path=str(SHOTS / "15-onboarding-review.png"))
        ob.click(".ob-steps li:nth-child(2) button")
        ob.wait_for_selector(".ob-body h2", timeout=3000)
        check("a step tapped from the summary shows that step's form",
              ob.locator(".ob-body input, .ob-body textarea").count() > 0 and ob.locator(".ob-nav button").count() > 0)
        ob.click(".ob-steps li:last-child button")
        ob.wait_for_selector(".ob-preview", timeout=5000)
        check("nothing saved before approval", not server_backend().profile["done"])
        ob.click(".ob-nav .primary")
        ob.wait_for_selector("#onboarding.hidden", state="attached", timeout=3000)
        check("profile saved after approval", server_backend().profile["done"]
              and "Poker Bank" in server_backend().profile["markdown"])

        server_backend().profile.update(done=False, skipped=False)
        later = phone.new_page()
        later.goto(BASE + "/")
        later.wait_for_selector("#onboarding:not(.hidden) .ob-body", timeout=5000)
        later.screenshot(path=str(SHOTS / "16-phone-onboarding.png"))
        later.click(".ob-head .tool")
        later.wait_for_selector("#onboarding.hidden", state="attached", timeout=3000)
        check("'later' closes it and it does not open by itself again", server_backend().profile["skipped"])
        server_backend().profile.update(done=True)

        # attaching files
        plan = SHOTS / "plan.md"
        plan.write_text("# תוכנית עסקית\n\nמחיר: 4,000 ₪ לחבילה.", encoding="utf-8")
        bad = SHOTS / "photo.png"
        bad.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
        dpage.set_input_files("#file-input", [str(plan), str(bad)])
        dpage.wait_for_selector(".attachments .file-chip.ready", timeout=4000)
        dpage.wait_for_selector(".attachments .file-chip.error", timeout=4000)
        check("an unsupported file shows a clear error", "PDF" in dpage.inner_text(".attachments .file-chip.error"))
        dpage.screenshot(path=str(SHOTS / "17-attach.png"))
        dpage.click(".attachments .file-chip.error .file-remove")
        check("a file can be removed before sending", dpage.locator(".attachments .file-chip").count() == 1)
        dpage.fill("#input", "תעבור על התוכנית")
        dpage.click("#send")
        dpage.wait_for_selector(".msg.user .sent-files .file-chip", timeout=5000)
        check("the file reaches the agents", server_backend().last_files
              and "4,000" in server_backend().last_files[0]["text"])
        check("the sent message shows the file, and the box is cleared",
              "plan.md" in dpage.inner_text(".msg.user .sent-files") and dpage.locator(".attachments .file-chip").count() == 0)
        dpage.wait_for_selector(".msg.agent.typed", timeout=8000)
        dpage.wait_for_timeout(1500)
        dpage.screenshot(path=str(SHOTS / "18-sent-file.png"))
        dpage.set_input_files("#file-input", [str(plan)])
        dpage.wait_for_selector(".attachments .file-chip.ready", timeout=4000)
        dpage.fill("#input", "")
        dpage.click("#send")
        dpage.wait_for_selector(".msg.user:last-of-type .sent-files", timeout=5000)
        check("a file can be sent without text", "תקרא" in dpage.locator(".msg.user .bubble").last.inner_text())
        dpage.wait_for_timeout(2500)

        # the "more" menu and settings
        check("menu items are hidden until the menu opens", not dpage.is_visible("#open-quota"))
        dpage.click("#menu-button")
        dpage.wait_for_selector("#menu:not(.hidden)", timeout=2000)
        check("menu shows settings, profile, usage and text size",
              all(dpage.is_visible(x) for x in ("#open-settings", "#open-profile", "#open-quota", "#zoom-in")))
        dpage.screenshot(path=str(SHOTS / "19-menu.png"))
        dpage.keyboard.press("Escape")
        check("Escape closes the menu", not dpage.is_visible("#menu"))
        dpage.click("#menu-button")
        dpage.click("#open-settings")
        dpage.wait_for_selector("#settings-panel:not(.hidden)", timeout=2000)
        check("settings show the current languages",
              dpage.get_attribute('.seg[data-key="ui_language"] button[data-value="he"]', "aria-checked") == "true")
        dpage.fill("#set-name", "רוני")
        dpage.wait_for_timeout(1200)
        check("the name is saved", server_backend().settings["display_name"] == "רוני")
        dpage.click('.seg[data-key="answer_language"] button[data-value="en"]')
        dpage.wait_for_timeout(600)
        check("answer language saved on its own", server_backend().settings["answer_language"] == "en"
              and server_backend().settings["ui_language"] == "he")
        dpage.wait_for_selector("#connectors .connector", timeout=4000)
        dpage.wait_for_function("document.getElementById('connectors-time').textContent.length > 0", timeout=4000)
        check("connections listed in settings", "Gmail" in dpage.inner_text("#connectors")
              and "עוד לא זמין לסוכנים" in dpage.inner_text("#connectors"))
        dpage.click('#connectors .conn-agent >> nth=3')
        dpage.wait_for_selector('#connectors .conn-agent.on', timeout=3000)
        check("an agent can be given read access", server_backend().grants["Gmail"] == ["researcher"])
        dpage.screenshot(path=str(SHOTS / "20-settings.png"), full_page=True)
        dpage.locator(".panel.settings").screenshot(path=str(SHOTS / "20b-settings-panel.png"))
        dpage.keyboard.press("Escape")
        dpage.wait_for_selector("#settings-panel.hidden", state="attached", timeout=3000)

        # an agent proposes an email: nothing runs until the second tap on Approve
        dpage.wait_for_function("!document.getElementById('send').disabled", timeout=8000)
        dpage.fill("#input", "תשלח מייל לליה עם הסיכום")
        dpage.click("#send")
        dpage.wait_for_selector(".action-card", timeout=8000)
        card = dpage.locator(".action-card").last
        check("action card shows what will be sent", "leah@example.com" in card.inner_text()
              and "שליחת מייל" in card.inner_text() and "ממתין לאישור שלך" in card.inner_text())
        card.scroll_into_view_if_needed()
        dpage.screenshot(path=str(SHOTS / "21-action-card.png"))
        card.locator(".approve").click()
        dpage.wait_for_timeout(300)
        check("one tap only arms the button", server_backend().actions["act-1"]["status"] == "pending")
        card.locator(".approve").click()
        dpage.wait_for_function("document.querySelector('.action-card').dataset.status === 'done'", timeout=5000)
        check("second tap runs it and the card shows the result", "המייל נשלח בהצלחה ל-leah@example.com" in card.inner_text()
              and card.locator("button").count() == 0)
        check("a finished card folds to one line", "folded" in card.get_attribute("class")
              and not card.locator(".action-details").is_visible())
        card.locator(".action-head").click()
        check("tapping it shows the details again", card.locator(".action-details").is_visible())
        card.locator(".action-head").click()
        check("the card links to the email in Gmail", card.locator(".action-link").get_attribute("href").startswith(
            "https://mail.google.com/") and "פתח ב-Gmail" in card.locator(".action-link").inner_text())
        dpage.screenshot(path=str(SHOTS / "21b-action-done.png"))
        dpage.wait_for_function("!document.getElementById('send').disabled", timeout=8000)
        dpage.fill("#input", "תמחור לפרויקט חדש")
        dpage.click("#send")
        dpage.wait_for_selector(".msg.agent .bubble.long", timeout=25000)
        long_bubble = dpage.locator(".msg.agent .bubble.long").last
        check("a long answer gets the document layout", long_bubble.locator("h3, h4, h5").count() == 3
              and long_bubble.locator("table").count() == 1)
        check("short table words are never broken inside", dpage.evaluate("""() => {
            const cells = [...document.querySelectorAll('.bubble.long td')].filter(td => td.textContent.trim() === 'גבוהה');
            return cells.length > 0 && cells.every(td => { const r = document.createRange(); r.selectNodeContents(td);
                return r.getClientRects().length === 1; });
        }"""))
        notes = dpage.locator(".msg.agent .notes").last
        check("memory notes fold into one line", "נשמר בזיכרון: רעיון, 2 החלטות" in notes.inner_text()
              and not notes.locator(".notes-list").is_visible())
        notes.locator(".notes-toggle").click()
        check("and open on tap", notes.locator(".notes-list").is_visible() and "Price at 4,500" in notes.inner_text())
        notes.locator(".notes-toggle").click()
        long_bubble.scroll_into_view_if_needed()
        dpage.wait_for_timeout(400)
        dpage.screenshot(path=str(SHOTS / "21c-long-answer.png"))
        dpage.click("#new-chat")
        dpage.wait_for_selector("#messages .empty", timeout=4000)
        check("new chat clears the conversation", dpage.locator("#messages .msg").count() == 0)
        dpage.reload()
        dpage.wait_for_function("window.__ready", timeout=8000)
        dpage.wait_for_timeout(500)
        check("and it stays clear after a reload", dpage.locator("#messages .msg").count() == 0)
        dpage.wait_for_selector("#past:not(.hidden) .past-item", timeout=4000)
        check("the earlier conversation is listed, titled by its first message", "בדיקה מהטלפון" in dpage.inner_text("#past-list"))
        dpage.screenshot(path=str(SHOTS / "21d-past.png"))
        dpage.click("#past-list .past-item:not(.current) .past-open")
        dpage.wait_for_selector("#messages .msg", timeout=4000)
        check("opening it brings the conversation back", "תמחור לפרויקט חדש" in dpage.inner_text("#messages"))
        dpage.click("#menu-button")
        dpage.click("#open-actions")
        dpage.wait_for_selector("#actions-list .log-entry", timeout=4000)
        log_text = dpage.inner_text("#actions-list")
        check("the action log shows proposal, approval and result",
              "סוכן הציע" in log_text and "אישרת" in log_text and "בוצע" in log_text, log_text[:200])
        dpage.locator("#actions-panel .panel").screenshot(path=str(SHOTS / "22-action-log.png"))
        dpage.keyboard.press("Escape")
        dpage.click("#menu-button")
        dpage.click("#open-settings")
        dpage.wait_for_selector("#settings-panel:not(.hidden)", timeout=3000)

        # switch the interface to English: both devices follow
        dpage.click('.seg[data-key="ui_language"] button[data-value="en"]')
        dpage.wait_for_function("document.documentElement.dir === 'ltr' && window.__ready", timeout=8000)
        page.wait_for_function("document.documentElement.dir === 'ltr' && window.__ready", timeout=8000)
        dpage.wait_for_timeout(800)
        check("English interface is left to right", dpage.evaluate("document.documentElement.lang") == "en")
        rail_text = dpage.inner_text("#projects")
        check("static text is in English", "General conversation" in rail_text and "Managed projects" in rail_text, rail_text[:120])
        check("agent names are in English", "Builder" in dpage.text_content("#map"))
        check("no Hebrew left on the English screen (outside conversations)",
              not dpage.evaluate("""() => {
                  const skip = el => el.closest('.msg, #messages, #project-list .project-name, input, textarea');
                  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                  const bad = [];
                  while (walker.nextNode()) {
                      const n = walker.currentNode;
                      if (!/[\u0590-\u05FF]/.test(n.nodeValue) || skip(n.parentElement)) continue;
                      if (n.parentElement.closest('[hidden], .hidden') || n.parentElement.closest('[lang="he"]')) continue;
                      bad.push(n.nodeValue.trim());
                  }
                  window.__hebrewLeft = bad;
                  return bad.length > 0;
              }"""), str(dpage.evaluate("window.__hebrewLeft")))
        check("the other device switched too", "Chat" in page.inner_text(".tabbar"))
        dpage.screenshot(path=str(SHOTS / "21-desktop-english.png"))
        page.screenshot(path=str(SHOTS / "22-phone-english.png"))
        dpage.click('#map .node[data-agent="builder"]', force=True)
        dpage.wait_for_function("document.getElementById('talk-name').textContent === 'Builder'", timeout=3000)
        dpage.wait_for_timeout(600)
        check("direct conversation header in English", "Message the Builder" in dpage.get_attribute("#input", "placeholder"))
        dpage.screenshot(path=str(SHOTS / "23-desktop-english-direct.png"))
        dpage.click("#talk-back")
        dpage.wait_for_timeout(500)

        # and back to Hebrew
        dpage.click("#menu-button")
        dpage.click("#open-settings")
        dpage.click('.seg[data-key="ui_language"] button[data-value="he"]')
        dpage.wait_for_function("document.documentElement.dir === 'rtl' && window.__ready", timeout=8000)
        page.wait_for_function("document.documentElement.dir === 'rtl' && window.__ready", timeout=8000)
        check("back to Hebrew", "שיחה כללית" in dpage.inner_text("#projects"))
        server_backend().save_settings({"answer_language": "he", "display_name": ""})
        dpage.wait_for_timeout(500)

        overflow = page.evaluate("document.documentElement.scrollWidth > innerWidth + 1")
        check("no horizontal overflow on phone", not overflow)
        dpage.screenshot(path=str(SHOTS / "5-desktop.png"))
        check("no JS errors", not errors, "; ".join(errors))
        browser.close()


_SERVER = {}


def server_backend():
    return _SERVER["server"].backend


def main():
    tmp = Path(tempfile.mkdtemp())
    config = tmp / "server.yaml"
    save_password(PASSWORD, config)
    server = AppServer(FakeBackend, port=PORT, config_path=config, sessions_path=tmp / "sessions.json")
    server.start(background=True)
    _SERVER["server"] = server
    time.sleep(0.3)
    try:
        cookie = api_tests(server)
        ui_tests(cookie)
    finally:
        server.stop()
    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed. Screenshots: {SHOTS}")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
