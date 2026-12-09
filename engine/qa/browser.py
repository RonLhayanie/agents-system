"""
Browser layer for the QA agent (Playwright, Chromium).

Model-written scenarios never run as code. They are lists of simple steps (click, fill, upload, wait, expect,
screenshot, goto) that this module interprets, with a safety filter:
- no clicks on destructive or money-related controls (delete, reset, pay, logout, ...)
- navigation stays on the app's own origin
- a cap on uploads per run (each upload can trigger a paid AI call inside the app)
"""

import re
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

DANGEROUS = re.compile(
    r"\b(מחק|מחקי|למחוק|מחיקה|הסר|הסרה|איפוס|התנתק|התנתקות|יציאה|תשלום|לתשלום|רכישה|קנה|שנה סיסמה|"
    r"delete|remove|reset|logout|log out|sign out|pay|purchase|buy|checkout|change password)\b",
    re.IGNORECASE,
)
MAX_UPLOADS_PER_RUN = 3
MAX_WAIT_MS = 15000
MAX_WAIT_FOR_TEXT_MS = 90000
STEP_TIMEOUT_MS = 12000
NAV_SELECTORS = "nav button, nav a, [role=tab], .tabbar button, [role=navigation] button"
LOADING_SELECTORS = ".spinner, .loading, [aria-busy=true], [class*=spinner], [class*=skeleton]"
FIXTURES_DIR = Path(__file__).resolve().parent.parent.parent / "qa" / "fixtures"

DEVICES = {
    "desktop": {"viewport": {"width": 1366, "height": 850}},
    "mobile": {
        "viewport": {"width": 390, "height": 844},
        "device_scale_factor": 3,
        "is_mobile": True,
        "has_touch": True,
        "user_agent": (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
            "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
        ),
    },
}


class Budget:
    """Shared limits for one QA run."""

    def __init__(self):
        self.uploads = 0
        self.shots = 0  # run-wide counter, so screenshot names never collide across sessions


class Session:
    def __init__(self, playwright, base_url, device, shots_dir, budget, extra_headers=None):
        self.base_url = base_url.rstrip("/") + "/"
        self.origin = urlparse(self.base_url).netloc
        self.device = device
        self.shots_dir = Path(shots_dir)
        self.shots_dir.mkdir(parents=True, exist_ok=True)
        self.budget = budget
        self.console_errors = []
        self.failed_requests = []
        self.shots = []

        self.browser = playwright.chromium.launch(args=[
            "--use-fake-ui-for-media-stream",
            "--use-fake-device-for-media-stream",
        ])
        self.context = self.browser.new_context(
            extra_http_headers=extra_headers or None,
            locale="he-IL",
            permissions=["camera", "microphone"],
            **DEVICES[device],
        )
        self.page = self.context.new_page()
        self.page.set_default_timeout(STEP_TIMEOUT_MS)
        self.page.on("console", self._on_console)
        self.page.on("pageerror", lambda exc: self.console_errors.append(f"page error: {exc}"))
        self.page.on("requestfailed", lambda req: self.failed_requests.append(
            {"url": req.url, "status": "failed", "reason": req.failure or ""}))
        self.page.on("response", self._on_response)

    def _on_console(self, msg):
        if msg.type == "error":
            self.console_errors.append(msg.text[:300])

    def _on_response(self, response):
        if response.status >= 400 and urlparse(response.url).netloc == self.origin:
            self.failed_requests.append({"url": response.url, "status": response.status, "reason": ""})

    def close(self):
        try:
            self.context.close()
            self.browser.close()
        except PlaywrightError:
            pass

    # ---------- basics ----------

    def open(self, path="/"):
        started = time.time()
        self.page.goto(urljoin(self.base_url, path.lstrip("/")), wait_until="domcontentloaded")
        self._settle()
        return round(time.time() - started, 2)

    def _settle(self, timeout_ms=8000):
        """Wait until the view looks finished: network quiet and no loading spinner on screen.
        A short pause first, because single-page apps often start their fetch just after the click."""
        self.page.wait_for_timeout(400)
        try:
            self.page.wait_for_load_state("networkidle", timeout=timeout_ms)
        except PlaywrightError:
            pass
        try:
            self.page.wait_for_function(
                """() => !Array.from(document.querySelectorAll(LOADING)).some(el => {
                    const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; })""".replace(
                    "LOADING", repr(LOADING_SELECTORS)),
                timeout=timeout_ms,
            )
        except PlaywrightError:
            pass  # still loading after the timeout: the screenshot will show it, and that is a real finding

    def screenshot(self, name):
        safe = re.sub(r"[^A-Za-z0-9_\u0590-\u05FF-]+", "-", name).strip("-")[:60] or "shot"
        self.budget.shots += 1
        path = self.shots_dir / f"{self.budget.shots:03d}-{self.device}-{safe}.png"
        try:
            self.page.screenshot(path=str(path), full_page=True)
            self.shots.append(path.name)
            return path.name
        except PlaywrightError:
            return None

    def visible_text(self, limit=1500):
        try:
            return self.page.inner_text("body")[:limit]
        except PlaywrightError:
            return ""

    def controls(self, limit=40):
        """Visible buttons, links and inputs on the current view, as short descriptions."""
        return self.page.evaluate(
            """(limit) => {
                const out = [];
                const visible = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
                for (const el of document.querySelectorAll('button, a[href], input, textarea, select, [role=button], [role=tab]')) {
                    if (!visible(el)) continue;
                    const tag = el.tagName.toLowerCase();
                    const text = (el.innerText || el.value || '').trim().replace(/\\s+/g, ' ').slice(0, 40);
                    const extra = el.getAttribute('placeholder') || el.getAttribute('aria-label') || el.getAttribute('type') || '';
                    out.push(tag + (text ? ' "' + text + '"' : '') + (extra ? ' [' + extra + ']' : ''));
                    if (out.length >= limit) break;
                }
                return out;
            }""",
            limit,
        )

    # ---------- login ----------

    def login(self, username, password):
        self.open("/")
        password_box = self.page.locator("input[type=password]")
        if password_box.count() == 0:
            return {"ok": True, "detail": "no login form found (already open)"}
        user_box = self.page.locator(
            "input:not([type=password]):not([type=hidden]):not([type=checkbox]):not([type=submit])").first
        user_box.fill(username)
        password_box.first.fill(password)
        submit = self.page.locator("form button, button[type=submit]").first
        submit.click()
        try:
            self.page.wait_for_function("() => !document.querySelector('input[type=password]')", timeout=15000)
        except PlaywrightError:
            return {"ok": False, "detail": "still on the login form after submitting", "text": self.visible_text(400)}
        self._settle()
        return {"ok": True, "detail": "logged in"}

    def open_dialog_title(self):
        dialog = self.page.locator("[role=dialog]:visible, dialog[open]").first
        try:
            if dialog.count() and dialog.is_visible():
                return dialog.get_attribute("aria-label") or "dialog"
        except PlaywrightError:
            pass
        return None

    def close_dialog(self):
        """Close a visible dialog with its own close control, or Escape. Returns True if it is gone."""
        dialog = self.page.locator("[role=dialog]:visible, dialog[open]").first
        closer = dialog.locator(
            "button[aria-label*='סגור'], button[aria-label*='close' i], button[aria-label*='סגירה']").first
        try:
            if closer.count():
                closer.click()
            else:
                self.page.keyboard.press("Escape")
            self.page.wait_for_timeout(400)
        except PlaywrightError:
            pass
        return self.open_dialog_title() is None

    def nav_items(self):
        items = []
        for el in self.page.locator(NAV_SELECTORS).all():
            try:
                if el.is_visible():
                    text = el.inner_text().strip().replace("\n", " ")
                    if text and not DANGEROUS.search(text) and text not in items:
                        items.append(text)
            except PlaywrightError:
                continue
        return items

    def click_nav(self, text):
        self.page.locator(NAV_SELECTORS).filter(has_text=text).first.click()
        self._settle(5000)

    # ---------- scenario steps ----------

    def _target(self, step):
        if step.get("selector"):
            return self.page.locator(step["selector"]).first
        if step.get("label"):
            return self.page.get_by_label(step["label"]).first
        if step.get("placeholder"):
            return self.page.get_by_placeholder(step["placeholder"]).first
        if step.get("text"):
            return self.page.get_by_text(step["text"]).first
        raise ValueError("step needs selector, label, placeholder or text")

    def run_step(self, step):
        """Returns (status, detail). status is 'ok', 'failed' or 'blocked'."""
        action = step.get("action")
        described = " ".join(str(step.get(k, "")) for k in ("text", "selector", "label", "placeholder"))
        try:
            if action == "goto":
                path = str(step.get("path", "/"))
                if not path.startswith("/") or path.startswith("//"):
                    return "blocked", "goto only allows paths on this app"
                self.open(path)
                return "ok", path

            if action == "click":
                if DANGEROUS.search(described):
                    return "blocked", f"destructive control skipped: {described.strip()}"
                self._target(step).click()
                self._settle(4000)
                return "ok", described.strip()

            if action == "fill":
                value = str(step.get("value", ""))[:500]
                self._target(step).fill(value)
                return "ok", described.strip()

            if action == "press":
                self.page.keyboard.press(str(step.get("key", "Enter")))
                self._settle(4000)
                return "ok", step.get("key")

            if action == "upload":
                if self.budget.uploads >= MAX_UPLOADS_PER_RUN:
                    return "blocked", "upload limit for this run reached"
                fixture = FIXTURES_DIR / Path(str(step.get("fixture", "meal.jpg"))).name
                if not fixture.exists():
                    return "failed", f"fixture missing: {fixture.name}"
                selector = step.get("selector") or "input[type=file]"
                self.page.locator(selector).first.set_input_files(str(fixture))
                self.budget.uploads += 1
                self._settle(8000)
                return "ok", fixture.name

            if action == "wait":
                self.page.wait_for_timeout(min(int(step.get("ms", 1000)), MAX_WAIT_MS))
                return "ok", ""

            if action == "wait_for_text":
                timeout = min(int(step.get("timeout_ms", 30000)), MAX_WAIT_FOR_TEXT_MS)
                self.page.get_by_text(str(step["text"])).first.wait_for(state="visible", timeout=timeout)
                return "ok", step["text"]

            if action == "expect_text":
                self.page.get_by_text(str(step["text"])).first.wait_for(state="visible", timeout=STEP_TIMEOUT_MS)
                return "ok", step["text"]

            if action == "expect_visible":
                self._target(step).wait_for(state="visible", timeout=STEP_TIMEOUT_MS)
                return "ok", described.strip()

            if action == "screenshot":
                name = self.screenshot(str(step.get("name", "step")))
                return ("ok", name) if name else ("failed", "screenshot failed")

            return "failed", f"unknown action: {action}"
        except (PlaywrightError, ValueError, KeyError, TypeError) as exc:
            return "failed", str(exc).splitlines()[0][:300]


def open_playwright():
    return sync_playwright().start()
