"""
Thin wrappers around the two CLIs. Each call returns an EngineResult; nothing here raises on model errors.

- Claude Code: prompt goes through stdin (claude is a .CMD shim, and cmd.exe limits arguments to ~8K chars).
  Claude agents may search and read the web only: no shell, no file edits.
- Antigravity: prompt goes as an argument; long prompts are written to a per-call file the agent is told to read.

On Windows, a timeout kills the whole process tree (the .CMD shim starts node as a grandchild, and killing
only the shim would leave the pipes open and hang). Child processes never open a console window.
"""

import json
import os
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

TIMEOUT_SECONDS = 600
AGY_MAX_ARG_CHARS = 20000  # agy is an .exe (32K command line limit); a .cmd shim is handled below
CLAUDE_ALLOWED_TOOLS = "WebSearch,WebFetch"
CLAUDE_DISALLOWED_TOOLS = "Bash,Edit,Write,NotebookEdit"
QUOTA_MARKERS = (
    "usage limit",
    "rate limit",
    "limit reached",
    "quota",
    "resource_exhausted",
    "too many requests",
)
IS_WINDOWS = os.name == "nt"


@dataclass
class EngineResult:
    ok: bool
    text: str
    error: str
    quota_exhausted: bool
    duration: float


def hidden_process_options():
    """Popen options that keep every console window hidden on Windows, including grandchildren.

    CREATE_NO_WINDOW alone is not enough: the child then has no console at all, so any console program it
    starts in turn (claude's node starts shells, git, ripgrep) opens a new visible console that flashes on
    screen. Giving the child its own console, hidden, means everything below it inherits that hidden one."""
    if not IS_WINDOWS:
        return {}
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 0  # SW_HIDE
    return {"creationflags": subprocess.CREATE_NEW_CONSOLE | subprocess.CREATE_NEW_PROCESS_GROUP, "startupinfo": info}


def _find(name):
    path = shutil.which(name)
    if path is None:
        raise FileNotFoundError(f"'{name}' was not found on PATH")
    return path


def _looks_like_quota(*texts):
    blob = " ".join(texts).lower()
    return any(marker in blob for marker in QUOTA_MARKERS)


def _kill_tree(proc):
    if IS_WINDOWS:
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    else:
        proc.kill()


def _run(args, stdin_text, cwd, timeout=None):
    timeout = timeout or TIMEOUT_SECONDS
    start = time.time()
    proc = subprocess.Popen(
        args,
        stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=cwd,
        **hidden_process_options(),
    )
    try:
        stdout, stderr = proc.communicate(input=stdin_text, timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        return None, "", f"timeout after {timeout}s", time.time() - start
    return proc.returncode, stdout.strip(), stderr.strip(), time.time() - start


def _run_streaming(args, stdin_text, cwd, on_line):
    """Like _run, but hands each stdout line to on_line as it arrives. Same timeout and tree-kill behavior."""
    start = time.time()
    proc = subprocess.Popen(
        args,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=cwd,
        **hidden_process_options(),
    )
    timed_out = threading.Event()

    def watchdog():
        timed_out.set()
        _kill_tree(proc)

    timer = threading.Timer(TIMEOUT_SECONDS, watchdog)
    timer.start()
    stderr_chunks = []
    reader = threading.Thread(target=lambda: stderr_chunks.append(proc.stderr.read()), daemon=True)
    reader.start()
    def feed():
        try:
            proc.stdin.write(stdin_text)
            proc.stdin.close()
        except OSError:
            pass

    writer = threading.Thread(target=feed, daemon=True)
    writer.start()
    try:
        for line in proc.stdout:
            on_line(line)
        proc.wait()
    finally:
        timer.cancel()
    reader.join(timeout=5)
    if timed_out.is_set():
        return None, "".join(stderr_chunks), time.time() - start, f"timeout after {TIMEOUT_SECONDS}s"
    return proc.returncode, "".join(stderr_chunks).strip(), time.time() - start, ""


def _claude_stream(base_args, prompt, cwd, on_delta):
    """Streams the answer text through on_delta(text_so_far). Returns None if the stream gave no result,
    so the caller can fall back to the plain JSON mode."""
    args = base_args + ["--output-format", "stream-json", "--verbose", "--include-partial-messages"]
    state = {"buffer": "", "result": None, "is_error": False}

    def handle(line):
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            return
        kind = event.get("type")
        if kind == "stream_event":
            inner = event.get("event") or {}
            if inner.get("type") == "message_start":
                state["buffer"] = ""
            elif inner.get("type") == "content_block_delta":
                delta = inner.get("delta") or {}
                if delta.get("type") == "text_delta":
                    state["buffer"] += delta.get("text", "")
                    try:
                        on_delta(state["buffer"])
                    except Exception:
                        pass
        elif kind == "result":
            state["result"] = str(event.get("result") or "").strip()
            state["is_error"] = bool(event.get("is_error"))

    code, stderr, duration, timeout_error = _run_streaming(args, prompt, cwd, handle)
    if timeout_error:
        return EngineResult(False, "", timeout_error, False, duration)
    if state["result"] is None:
        return None
    ok = code == 0 and not state["is_error"] and bool(state["result"])
    error = "" if ok else (state["result"] or stderr or f"exit code {code}")
    return EngineResult(ok, state["result"] if ok else "", error, not ok and _looks_like_quota(error), duration)


RULES_DIR = Path(__file__).resolve().parent.parent / "runtime" / "claude-rules"
MAX_RULE_ARG_CHARS = 1500


def _split(rules):
    return [r for r in (rules or "").split(",") if r]


def _rules_file(allowed, denied):
    """Writes long tool rules to a settings file, because cmd.exe limits a command line to ~8K characters
    (connector tool lists can be much longer). Same content, same file: one file per distinct rule set."""
    import hashlib
    data = {"permissions": {"allow": allowed, "deny": denied}}
    text = json.dumps(data, indent=2)
    RULES_DIR.mkdir(parents=True, exist_ok=True)
    path = RULES_DIR / (hashlib.sha1(text.encode("utf-8")).hexdigest()[:16] + ".json")
    if not path.exists():
        tmp = path.with_suffix(f".{uuid.uuid4().hex[:6]}.tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
    return path


def run_claude(model_id, prompt, cwd, on_delta=None, tools=None, add_dirs=None,
               disallowed=None, permission_mode=None, settings=None, timeout=None):
    """tools: override the allowed tool list (e.g. "Read,Glob,Grep" for the QA agent).
    add_dirs: extra folders the model may read (e.g. an app's source code).
    disallowed, permission_mode, settings, timeout: used only by the builder (engine/builder.py), which runs
    with edit rights inside one project, a guard hook in `settings`, and a longer timeout. on_delta is ignored
    when timeout is set (the streaming path keeps the default timeout)."""
    allowed_rules = tools or CLAUDE_ALLOWED_TOOLS
    denied_rules = disallowed if disallowed is not None else CLAUDE_DISALLOWED_TOOLS
    try:
        base_args = [_find("claude"), "-p", "--model", model_id]
        if settings is None and len(allowed_rules) + len(denied_rules) > MAX_RULE_ARG_CHARS:
            # Long connector rules go in a settings file; the basic blocks stay on the command line too.
            settings = _rules_file(_split(allowed_rules), _split(denied_rules))
            base_args += ["--disallowedTools", CLAUDE_DISALLOWED_TOOLS]
        else:
            base_args += ["--allowedTools", allowed_rules, "--disallowedTools", denied_rules]
        if permission_mode:
            base_args += ["--permission-mode", permission_mode]
        if settings:
            base_args += ["--settings", str(settings)]
    except FileNotFoundError as exc:
        return EngineResult(False, "", str(exc), False, 0.0)
    for folder in add_dirs or []:
        base_args += ["--add-dir", str(folder)]

    if on_delta is not None and timeout is None:
        try:
            streamed = _claude_stream(base_args, prompt, cwd, on_delta)
            if streamed is not None:
                return streamed
        except Exception:
            pass  # any streaming problem: fall back to the proven JSON mode below

    args = base_args + ["--output-format", "json"]
    code, stdout, stderr, duration = _run(args, prompt, cwd, timeout)

    text, is_error = stdout, False
    try:
        data = json.loads(stdout)
        text = str(data.get("result", "")).strip()
        is_error = bool(data.get("is_error", False))
    except (json.JSONDecodeError, AttributeError):
        pass

    ok = code == 0 and not is_error and bool(text)
    error = "" if ok else (stderr or text or f"exit code {code}")
    return EngineResult(ok, text if ok else "", error, not ok and _looks_like_quota(error), duration)


def run_agy(model_id, prompt, cwd, on_delta=None, tools=None, add_dirs=None):
    # agy -p does not stream and has its own tools; on_delta, tools and add_dirs are accepted and ignored.
    try:
        agy = _find("agy")
    except FileNotFoundError as exc:
        return EngineResult(False, "", str(exc), False, 0.0)

    prompt_file = None
    is_shim = agy.lower().endswith((".cmd", ".bat"))
    if len(prompt) > AGY_MAX_ARG_CHARS or (is_shim and ("\n" in prompt or len(prompt) > 7000)):
        prompt_file = Path(cwd) / f"prompt_{uuid.uuid4().hex[:8]}.md"
        prompt_file.write_text(prompt, encoding="utf-8")
        prompt = (
            f"Read the file {prompt_file.name} in the current directory and follow its instructions exactly. "
            "Reply only with the answer it asks for."
        )

    try:
        args = [agy, "--model", model_id, "-p", prompt]
        code, stdout, stderr, duration = _run(args, None, cwd)
    finally:
        if prompt_file is not None:
            prompt_file.unlink(missing_ok=True)

    ok = code == 0 and bool(stdout)
    error = "" if ok else (stderr or stdout or f"exit code {code}")
    return EngineResult(ok, stdout if ok else "", error, not ok and _looks_like_quota(error), duration)


PROVIDERS = {
    "claude": run_claude,
    "agy": run_agy,
}
