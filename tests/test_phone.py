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

    def state(self):
        return {"agents": ["strategist", "critic", "researcher", "builder", "qa"],
                "targets": ["manager", "strategist", "critic", "researcher", "builder", "qa"],
                "models": ["auto", "claude-opus"], "agent_models": {}, "busy": self.busy,
                "claude_usage_url": "https://claude.ai/settings/usage"}

    def messages(self):
        return list(self._log)

    def quota(self):
        return {"local": {"windows": {"5h": {}, "7d": {}}, "last_quota_hit": None},
                "antigravity": {"text": "fake", "hint": ""}, "checked_at": "2026-12-09T16:00:00"}

    def send(self, text, target="manager", model="auto"):
        if self.busy:
            return {"accepted": False, "reason": "busy"}
        self.busy = True
        message = {"kind": "user", "text": text, "target": target}
        self._log.append(message)
        self.emit("user_message", message)
        threading.Thread(target=self._run, args=(text,), daemon=True).start()
        return {"accepted": True}

    def _run(self, text):
        self.emit("turn_started", {"target": "manager"})
        self.emit("step", {"agent": "manager", "role": "routing", "model": "gemini-fast", "duration": 0,
                           "ok": True, "note": "", "phase": "start"})
        time.sleep(0.3)
        self.emit("step", {"agent": "manager", "role": "routing", "model": "gemini-fast", "duration": 0.3,
                           "ok": True, "note": "", "phase": "done"})
        self.emit("draft", {"agent": "strategist", "text": "טיוטה..."})
        time.sleep(0.3)
        answer = {"kind": "answer", "speaker": "strategist", "model": "claude-opus",
                  "text": "**תשובה** ל: " + text, "saved_ideas": [], "decisions": [], "lessons": [], "warning": ""}
        self._log.append(answer)
        self.emit("answer", {k: v for k, v in answer.items() if k != "kind"})
        self.busy = False
        self.emit("turn_finished", {})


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
        check("side panel off-screen on phone",
              page.evaluate("document.getElementById('side').getBoundingClientRect().top >= innerHeight - 1"))
        page.screenshot(path=str(SHOTS / "2-phone-empty.png"))

        # second device (desktop) sees what the phone sends
        desk = browser.new_context(viewport={"width": 1366, "height": 850})
        desk.add_cookies([{"name": name, "value": value, "url": BASE}])
        dpage = desk.new_page()
        dpage.goto(BASE + "/")
        dpage.wait_for_function("window.__ready === true", timeout=5000)

        page.fill("#input", "בדיקה מהטלפון")
        page.click("#send")
        page.wait_for_selector(".msg.agent:not(.draft)", timeout=8000)
        dpage.wait_for_selector(".msg.agent:not(.draft)", timeout=8000)
        check("phone gets the answer", "בדיקה מהטלפון" in page.inner_text(".msg.agent:not(.draft) .bubble"))
        check("desktop sees the phone's message", "בדיקה מהטלפון" in dpage.inner_text(".msg.user .bubble"))
        check("one user message each (no duplicates)",
              page.locator(".msg.user").count() == 1 and dpage.locator(".msg.user").count() == 1)
        page.wait_for_selector("#status.hidden", state="attached", timeout=5000)
        page.screenshot(path=str(SHOTS / "3-phone-answer.png"))

        page.click("#toggle-side")
        page.wait_for_timeout(400)
        check("map opens on phone", page.evaluate("document.getElementById('side').getBoundingClientRect().top < 5"))
        page.screenshot(path=str(SHOTS / "4-phone-map.png"))
        page.click("#close-side")
        page.wait_for_timeout(400)

        fresh = phone.new_page()
        fresh.goto(BASE + "/")
        fresh.wait_for_function("window.__ready === true", timeout=5000)
        check("history replays on a new page", fresh.locator(".msg.agent").count() == 1)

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
