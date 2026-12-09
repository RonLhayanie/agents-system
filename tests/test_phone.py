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


class FakeBackend:
    """Mimics engine.app_backend.Backend: records messages and emits the same events."""

    def __init__(self, emit):
        self.emit = emit
        self._log = []
        self.busy = False
        self.pending = set()

    def state(self):
        return {"agents": ["strategist", "critic", "researcher", "builder", "qa"],
                "targets": ["manager", "strategist", "critic", "researcher", "builder", "qa"],
                "models": ["auto", "claude-opus"], "agent_models": {}, "busy": self.busy,
                "claude_usage_url": "https://claude.ai/settings/usage", "pending_jobs": sorted(self.pending),
                "projects": [{"id": "coach-app", "name": "המאמן שלך", "url": "https://ron-coach.vercel.app",
                              "repo": "RonLhayanie/Coach", "pending": len(self.pending),
                              "last": {"status": "awaiting_approval", "task": "fix demo", "updated": "",
                                       "pr_url": "https://github.com/x/y/pull/1", "preview_url": "https://preview"}
                              if self.pending else None}]}

    def messages(self, thread=None, target=None):
        thread = thread or "general"
        target = target or "manager"
        return [m for m in self._log if m.get("thread", "general") == thread and m.get("target", "manager") == target]

    def quota(self):
        return {"local": {"windows": {"5h": {}, "7d": {}}, "last_quota_hit": None},
                "antigravity": {"text": "fake", "hint": ""}, "checked_at": "2026-12-09T16:00:00"}

    def send(self, text, target="manager", model="auto", project=None):
        if self.busy:
            return {"accepted": False, "reason": "busy"}
        self.busy = True
        self.thread = project or "general"
        self.target = target or "manager"
        message = {"kind": "user", "text": text, "target": self.target, "thread": self.thread}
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
                  "text": "**תשובה** ל: " + text, "saved_ideas": [], "decisions": [], "lessons": [], "warning": "",
                  "approval": None, "thread": self.thread}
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
        answer = {"kind": "answer", "speaker": who, "model": "claude-sonnet", "text": "ישירות ממני: " + text,
                  "saved_ideas": [], "decisions": [], "lessons": [], "warning": "", "approval": None,
                  "thread": thread, "target": who}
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

        overflow = page.evaluate("document.documentElement.scrollWidth > innerWidth + 1")
        check("no horizontal overflow on phone", not overflow)
        dpage.screenshot(path=str(SHOTS / "5-desktop.png"))
        check("no JS errors", not errors, "; ".join(errors))
        browser.close()


def main():
    tmp = Path(tempfile.mkdtemp())
    config = tmp / "server.yaml"
    save_password(PASSWORD, config)
    server = AppServer(FakeBackend, port=PORT, config_path=config, sessions_path=tmp / "sessions.json")
    server.start(background=True)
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
