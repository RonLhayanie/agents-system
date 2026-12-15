"""
Keeps the agents server running: starts server.py, restarts it if it stops or stops answering.

    pythonw supervisor.py

install_autostart.ps1 registers it to start when Ron logs in to Windows, so after a reboot or a crash the
system comes back by itself, also when Ron is away from home. Only one supervisor runs at a time.

- The server stopped: start it again after 2 seconds, doubling up to 5 minutes if it keeps stopping right after start.
- The server is running but /api/health has not answered 3 checks in a row: stop it and start it again.
- Another server already answers on the port (started by hand): wait and keep checking, start nothing.
Everything it does goes to logs/supervisor.log.
"""

import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG_PATH = ROOT / "logs" / "supervisor.log"
CHECK_SECONDS = 30
POLL_SECONDS = 2
IDLE_CHECK_SECONDS = 3
GRACE_SECONDS = 60
MISSES_BEFORE_RESTART = 3
FIRST_BACKOFF = 2
MAX_BACKOFF = 300
STABLE_SECONDS = 600
EXIT_PORT_IN_USE = 3
LOCK_PORT_OFFSET = 1000

sys.path.insert(0, str(ROOT))
from engine.web_server import CONFIG_PATH, DEFAULT_PORT, HOST, load_config  # noqa: E402


def log(text):
    LOG_PATH.parent.mkdir(exist_ok=True)
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}\n")


def port():
    return int(load_config(CONFIG_PATH).get("port", DEFAULT_PORT))


def healthy(server_port, timeout=10):
    try:
        with urllib.request.urlopen(f"http://{HOST}:{server_port}/api/health", timeout=timeout) as response:
            return response.status == 200
    except Exception:
        return False


def single_instance(server_port):
    """A socket only one supervisor can hold. Kept open for the life of the process."""
    lock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        lock.bind((HOST, server_port + LOCK_PORT_OFFSET))
        lock.listen(1)
    except OSError:
        return None
    return lock


def run_once(server_port):
    """Start the server and watch it until it exits. Returns (exit code, seconds it ran)."""
    started = time.time()
    proc = subprocess.Popen([sys.executable, str(ROOT / "server.py")], cwd=str(ROOT))
    log(f"server started (pid {proc.pid})")
    misses, last_check = 0, time.time()
    while proc.poll() is None:
        time.sleep(POLL_SECONDS)
        if proc.poll() is not None or time.time() - started < GRACE_SECONDS or time.time() - last_check < CHECK_SECONDS:
            continue
        last_check = time.time()
        misses = 0 if healthy(server_port) else misses + 1
        if misses >= MISSES_BEFORE_RESTART:
            log(f"server did not answer {misses} checks in a row, restarting it")
            proc.kill()
            proc.wait()
    return proc.returncode, time.time() - started


def main():
    server_port = port()
    lock = single_instance(server_port)
    if lock is None:
        return  # another supervisor is already watching
    log("supervisor started")
    backoff = FIRST_BACKOFF
    while True:
        if healthy(server_port, timeout=3):
            time.sleep(IDLE_CHECK_SECONDS)  # a server started by hand is running; take over as soon as it stops
            continue
        code, ran = run_once(server_port)
        if code == EXIT_PORT_IN_USE:
            time.sleep(CHECK_SECONDS)
            continue
        # A server that ran a while (stopped by Restart.bat, or crashed once) comes back at once;
        # only one that keeps stopping right after start waits longer each time.
        backoff = FIRST_BACKOFF if ran > GRACE_SECONDS else min(backoff * 2, MAX_BACKOFF)
        log(f"server stopped (exit code {code}, ran {round(ran)}s); starting again in {backoff}s")
        time.sleep(backoff)


if __name__ == "__main__":
    main()
