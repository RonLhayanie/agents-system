"""
Runs the agents engine as a local web server, without a window.

    python server.py           (or pythonw server.py to run hidden)

Normally supervisor.py starts it (install it once with install_autostart.ps1), restarts it when it stops,
and Restart.bat restarts it after an update.

The desktop window (app.py) and the phone both connect to it. Phone access goes through
`tailscale serve`, see docs/phone-access.md.
"""

import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG_PATH = ROOT / "logs" / "server.log"

if sys.stdout is None or sys.stderr is None:
    LOG_PATH.parent.mkdir(exist_ok=True)
    _log = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stdout or _log
    sys.stderr = sys.stderr or _log

from engine import backup  # noqa: E402
from engine.app_backend import Backend  # noqa: E402
from engine.web_server import AppServer, CONFIG_PATH, DEFAULT_PORT, HOST, load_config  # noqa: E402

LAUNCH_FILE = ROOT / "logs" / "launch_url.txt"
EXIT_PORT_IN_USE = 3  # supervisor.py waits instead of restarting


def port_in_use(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((HOST, port)) == 0


def configured_port():
    return int(load_config(CONFIG_PATH).get("port", DEFAULT_PORT))


def main():
    port = configured_port()
    if port_in_use(port):
        print(f"Port {port} is already in use. The server is probably running already.")
        sys.exit(EXIT_PORT_IN_USE)
    if not load_config(CONFIG_PATH).get("password"):
        print("No phone password yet. Run: python set_password.py   (the desktop window works without one)")
    server = AppServer(Backend, port=port)
    LAUNCH_FILE.parent.mkdir(exist_ok=True)
    LAUNCH_FILE.write_text(server.launch_url, encoding="utf-8")
    print(f"Agents server on http://{HOST}:{port}")
    backup.start_daily()
    server.start(background=False)


if __name__ == "__main__":
    main()
