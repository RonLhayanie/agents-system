"""
Local web server for the agents app: the desktop window and the phone both talk to it.

Binds to 127.0.0.1 only. Remote access goes through `tailscale serve`, which keeps the app
off the public internet. Every API call needs a session cookie, obtained with the password
(phone) or with a one-time launch key (desktop window).

Endpoints:
    GET  /                    static UI from ui/
    GET  /api/launch?k=KEY    desktop window login, redirects to /
    POST /api/login           {"password": "..."}
    POST /api/logout
    GET  /api/state
    GET  /api/history
    GET  /api/quota
    GET  /api/settings        interface language, answer language, display name
    POST /api/settings        change any of them (shared by every device)
    GET  /api/connectors      connected apps and which agents may read them
    POST /api/connectors/refresh | grant {"name", "agent", "allowed"}
    GET  /api/actions         the action log (proposals, approvals, results, grants, builder decisions)
    POST /api/conversation/new {"thread", "target"}: keep this conversation in the list and start a new one
    GET  /api/conversations?thread=&target=   earlier conversations of one place
    POST /api/conversations/open | delete {"id"}
    POST /api/actions/decide  {"id", "approve"}: Ron's Approve / Cancel on an action an agent proposed
    POST /api/upload          {"name": "...", "data": "<base64>"} -> {"id", "name", "chars"}
    POST /api/send            {"text": "...", "target": "...", "model": "...", "attachments": ["<upload id>"]}
    POST /api/decide          {"job_id": "...", "approve": true|false}  (builder approval)
    GET  /api/profile         the owner profile and onboarding answers
    POST /api/profile/<action> answers | document | compose | save | add | skip
    GET  /api/events          Server-Sent Events stream of engine events
"""

import hashlib
import hmac
import json
import mimetypes
import queue
import secrets
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import yaml

from engine import settings

ROOT = Path(__file__).resolve().parent.parent
UI_DIR = ROOT / "ui"
CONFIG_PATH = ROOT / "config" / "server.yaml"
SESSIONS_PATH = ROOT / "logs" / "web_sessions.json"

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
COOKIE_NAME = "agents_session"
SESSION_DAYS = 30
HEARTBEAT_SECONDS = 15
MAX_BODY_BYTES = 200_000
MAX_UPLOAD_BODY_BYTES = 9_000_000  # CV upload, base64
LOGIN_WINDOW_SECONDS = 600
LOGIN_MAX_FAILURES = 5
PBKDF2_ROUNDS = 240_000

mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("text/javascript", ".js")


# ---------- password ----------

def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), PBKDF2_ROUNDS)
    return {"salt": salt, "hash": digest.hex(), "rounds": PBKDF2_ROUNDS}


def check_password(password, record):
    if not record or not isinstance(password, str):
        return False
    rounds = int(record.get("rounds", PBKDF2_ROUNDS))
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(record["salt"]), rounds)
    return hmac.compare_digest(digest.hex(), record["hash"])


def load_config(path=CONFIG_PATH):
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def save_password(password, path=CONFIG_PATH):
    config = load_config(path)
    config["password"] = hash_password(password)
    config.setdefault("port", DEFAULT_PORT)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")


# ---------- sessions ----------

class Sessions:
    """Session tokens, stored hashed on disk so a phone stays logged in across restarts."""

    def __init__(self, path=SESSIONS_PATH):
        self.path = path
        self._lock = threading.Lock()
        self._items = {}
        if path and path.exists():
            try:
                self._items = json.loads(path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                self._items = {}
        self._prune()

    @staticmethod
    def _key(token):
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def create(self, kind):
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._items[self._key(token)] = {"kind": kind, "expires": time.time() + SESSION_DAYS * 86400}
            self._save()
        return token

    def valid(self, token):
        if not token:
            return False
        with self._lock:
            item = self._items.get(self._key(token))
            return bool(item) and item["expires"] > time.time()

    def drop(self, token):
        with self._lock:
            self._items.pop(self._key(token or ""), None)
            self._save()

    def _prune(self):
        now = time.time()
        self._items = {k: v for k, v in self._items.items() if v.get("expires", 0) > now}

    def _save(self):
        if not self.path:
            return
        self._prune()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self._items), encoding="utf-8")


# ---------- event fan-out ----------

class Hub:
    """Broadcasts engine events to every connected client."""

    def __init__(self):
        self._clients = set()
        self._lock = threading.Lock()

    def subscribe(self):
        q = queue.Queue(maxsize=500)
        with self._lock:
            self._clients.add(q)
        return q

    def unsubscribe(self, q):
        with self._lock:
            self._clients.discard(q)

    def emit(self, name, payload):
        message = {"name": name, "payload": payload}
        with self._lock:
            clients = list(self._clients)
        for q in clients:
            try:
                q.put_nowait(message)
            except queue.Full:
                self.unsubscribe(q)

    def count(self):
        with self._lock:
            return len(self._clients)


# ---------- server ----------

class AppServer:
    def __init__(self, backend_factory, port=None, config_path=CONFIG_PATH, sessions_path=SESSIONS_PATH):
        self.config = load_config(config_path)
        self.port = int(port or self.config.get("port", DEFAULT_PORT))
        self.hub = Hub()
        self.backend = backend_factory(self.hub.emit)
        self.sessions = Sessions(sessions_path)
        self.launch_key = secrets.token_urlsafe(24)
        self._failures = []
        self._failures_lock = threading.Lock()
        self._httpd = None

    @property
    def launch_url(self):
        return f"http://{HOST}:{self.port}/api/launch?k={self.launch_key}"

    def login_allowed(self):
        now = time.time()
        with self._failures_lock:
            self._failures = [t for t in self._failures if now - t < LOGIN_WINDOW_SECONDS]
            return len(self._failures) < LOGIN_MAX_FAILURES

    def login_failed(self):
        with self._failures_lock:
            self._failures.append(time.time())

    def start(self, background=True):
        server = self

        class Handler(RequestHandler):
            app = server

        self._httpd = ThreadingHTTPServer((HOST, self.port), Handler)
        self._httpd.daemon_threads = True
        if background:
            threading.Thread(target=self._httpd.serve_forever, daemon=True).start()
        else:
            self._httpd.serve_forever()

    def stop(self):
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()


class RequestHandler(BaseHTTPRequestHandler):
    app = None
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    # ---------- helpers ----------

    def _token(self):
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        morsel = cookie.get(COOKIE_NAME)
        return morsel.value if morsel else None

    def _authed(self):
        return self.app.sessions.valid(self._token())

    def _security_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")

    def _json(self, status, data, cookie=None):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _cookie(self, token, max_age):
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
        return f"{COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={max_age}{secure}"

    def _read_body(self, limit=MAX_BODY_BYTES):
        """Always consumes the request body, so a kept-alive connection is never left mid-request."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > limit:
            self.close_connection = True
            return None
        raw = self.rfile.read(length) if length > 0 else b""
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            return None
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        return data if isinstance(data, dict) else None

    # ---------- routing ----------

    def do_GET(self):
        url = urlparse(self.path)
        path = url.path
        if path == "/api/launch":
            return self._launch(parse_qs(url.query).get("k", [""])[0])
        if path == "/api/health":  # for supervisor.py; says nothing but "alive"
            return self._json(200, {"ok": True})
        if path.startswith("/api/"):
            if not self._authed():
                return self._json(401, {"error": "login required"})
            if path == "/api/state":
                state = self.app.backend.state()
                state["clients"] = self.app.hub.count()
                return self._json(200, state)
            if path == "/api/conversations":
                query = parse_qs(url.query)
                code, body = self.app.backend.conversations_call("list", {
                    "thread": query.get("thread", [""])[0], "target": query.get("target", [""])[0]})
                return self._json(code, body)
            if path == "/api/history":
                query = parse_qs(url.query)
                thread = query.get("thread", [""])[0] or None
                target = query.get("target", [""])[0] or None
                return self._json(200, {"messages": self.app.backend.messages(thread, target)})
            if path == "/api/settings":
                return self._json(200, settings.load())
            if path == "/api/connectors":
                code, body = self.app.backend.connectors_call("get", {})
                return self._json(code, body)
            if path == "/api/actions":
                return self._json(200, self.app.backend.action_log())
            if path == "/api/profile":
                code, body = self.app.backend.profile_call("get", {})
                return self._json(code, body)
            if path == "/api/quota":
                return self._json(200, self.app.backend.quota())
            if path == "/api/events":
                return self._events()
            return self._json(404, {"error": "not found"})
        return self._static(path)

    def do_POST(self):
        path = urlparse(self.path).path
        upload = path in ("/api/profile/document", "/api/upload") and self._authed()
        data = self._read_body(MAX_UPLOAD_BODY_BYTES if upload else MAX_BODY_BYTES)
        if path == "/api/login":
            return self._login(data)
        if path == "/api/logout":
            self.app.sessions.drop(self._token())
            return self._json(200, {"ok": True}, cookie=self._cookie("", 0))
        if not self._authed():
            return self._json(401, {"error": "login required"})
        if data is None:
            return self._json(400, {"error": "bad request"})
        if path == "/api/send":
            project = data.get("project")
            attachments = data.get("attachments")
            result = self.app.backend.send(str(data.get("text", "")), str(data.get("target", "manager")),
                                           str(data.get("model", "auto")),
                                           str(project) if isinstance(project, str) and project else None,
                                           attachments if isinstance(attachments, list) else None)
            return self._json(200, result)
        if path == "/api/settings":
            code, body = self.app.backend.save_settings(data)
            return self._json(code, body)
        if path.startswith("/api/connectors/"):
            code, body = self.app.backend.connectors_call(path[len("/api/connectors/"):], data)
            return self._json(code, body)
        if path in ("/api/conversations/open", "/api/conversations/delete"):
            code, body = self.app.backend.conversations_call(path.rsplit("/", 1)[1], data)
            return self._json(code, body)
        if path == "/api/conversation/new":
            code, body = self.app.backend.new_conversation(str(data.get("thread") or ""), str(data.get("target") or ""))
            return self._json(code, body)
        if path == "/api/actions/decide":
            code, body = self.app.backend.action_decide(str(data.get("id", "")), bool(data.get("approve")))
            return self._json(code, body)
        if path == "/api/upload":
            code, body = self.app.backend.upload(str(data.get("name", "")), str(data.get("data", "")))
            return self._json(code, body)
        if path.startswith("/api/profile/"):
            code, body = self.app.backend.profile_call(path[len("/api/profile/"):], data)
            return self._json(code, body)
        if path == "/api/decide":
            job_id = str(data.get("job_id", ""))
            if not job_id or not isinstance(data.get("approve"), bool):
                return self._json(400, {"error": "bad request"})
            return self._json(200, self.app.backend.decide(job_id, data["approve"]))
        return self._json(404, {"error": "not found"})

    # ---------- handlers ----------

    def _launch(self, key):
        if not key or not hmac.compare_digest(key, self.app.launch_key):
            return self._json(403, {"error": "bad key"})
        token = self.app.sessions.create("desktop")
        self.send_response(302)
        self.send_header("Location", "/")
        self.send_header("Set-Cookie", self._cookie(token, SESSION_DAYS * 86400))
        self.send_header("Content-Length", "0")
        self._security_headers()
        self.end_headers()

    def _login(self, data):
        if not self.app.login_allowed():
            return self._json(429, {"error": "too many attempts, wait 10 minutes"})
        record = self.app.config.get("password")
        if not record:
            return self._json(503, {"error": "no password set, run set_password.py on the computer"})
        if data is None or not check_password(data.get("password"), record):
            self.app.login_failed()
            return self._json(401, {"error": "wrong password"})
        token = self.app.sessions.create("phone")
        return self._json(200, {"ok": True}, cookie=self._cookie(token, SESSION_DAYS * 86400))

    def _events(self):
        q = self.app.hub.subscribe()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        try:
            self.wfile.write(b"retry: 3000\n\n")
            self.wfile.flush()
            while True:
                try:
                    message = q.get(timeout=HEARTBEAT_SECONDS)
                    data = json.dumps(message, ensure_ascii=False)
                    self.wfile.write(f"data: {data}\n\n".encode("utf-8"))
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            self.app.hub.unsubscribe(q)
            self.close_connection = True

    def _static(self, path):
        if path in ("", "/"):
            path = "/index.html"
        target = (UI_DIR / path.lstrip("/")).resolve()
        if UI_DIR.resolve() not in target.parents or not target.is_file():
            return self._json(404, {"error": "not found"})
        body = target.read_bytes()
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript") or ctype.endswith("json"):
            ctype += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)
