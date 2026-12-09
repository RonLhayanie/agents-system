"""
Desktop app: a native window on the local agents server.

    python app.py          (or double-click Agents.bat)

If server.py is already running (for example from the Startup folder, so the phone can reach it),
the window connects to it. Otherwise the server starts inside this process and stops with the window.
"""

import os
import sys
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG_PATH = ROOT / "logs" / "app.log"

# pythonw (no console) has no stdout/stderr; send them to a log file so errors are kept, not lost.
if sys.stdout is None or sys.stderr is None:
    LOG_PATH.parent.mkdir(exist_ok=True)
    _log = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stdout or _log
    sys.stderr = sys.stderr or _log

import webview  # noqa: E402

from engine import quota  # noqa: E402
from engine.app_backend import Backend  # noqa: E402
from engine.memory import MEMORY_DIR  # noqa: E402
from engine.web_server import AppServer  # noqa: E402
from server import LAUNCH_FILE, configured_port, port_in_use  # noqa: E402

SERVER_WAIT_SECONDS = 5


class DesktopApi:
    """Things only the desktop can do. Callable from JavaScript as window.pywebview.api.<name>(...)."""

    def open_url(self, url):
        if isinstance(url, str) and url.startswith(("https://", "http://")):
            webbrowser.open(url)
            return {"opened": True}
        return {"opened": False, "reason": "only http(s) links"}

    def open_claude_usage(self):
        webbrowser.open(quota.CLAUDE_USAGE_URL)
        return {"opened": True}

    def open_memory(self):
        if hasattr(os, "startfile"):
            os.startfile(MEMORY_DIR)
            return {"opened": True}
        return {"opened": False, "reason": "not on Windows"}


def launch_url():
    """Uses the running server if there is one, else starts one in this process."""
    port = configured_port()
    if port_in_use(port):
        deadline = time.time() + SERVER_WAIT_SECONDS
        while time.time() < deadline:
            if LAUNCH_FILE.exists():
                return LAUNCH_FILE.read_text(encoding="utf-8").strip()
            time.sleep(0.2)
        raise SystemExit(f"Port {port} is busy but {LAUNCH_FILE} is missing. Close the other server and retry.")
    server = AppServer(Backend, port=port)
    server.start(background=True)
    return server.launch_url


def main():
    url = launch_url()
    webview.create_window(
        "Agents",
        url=url,
        js_api=DesktopApi(),
        width=1320,
        height=860,
        min_size=(960, 620),
        background_color="#0f1115",
        text_select=True,
    )
    webview.start()


if __name__ == "__main__":
    main()
