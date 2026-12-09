"""
Step 1: verify that Claude Code and Antigravity CLI can be driven from a script on Windows.

Usage:
    python check_engines.py

Prerequisites:
    - Claude Code installed and logged in with your Pro account (run `claude` once interactively).
    - Antigravity CLI installed and logged in with your Google AI Pro account (run `agy` once interactively).
    - Optional: `pip install pywinpty` to test the PTY fallback for agy.
"""

import json
import shutil
import subprocess
import sys
import time

TIMEOUT_SECONDS = 180
PING_PROMPT = "Reply with exactly the word PONG and nothing else."
HEBREW_PROMPT = "Answer in one short Hebrew sentence: what is the capital of Israel?"

CLAUDE_MODELS = ["claude-sonnet-5-5", "claude-opus-5-5"]


def find_executable(name):
    path = shutil.which(name)
    if path is None:
        print(f"[MISSING] '{name}' was not found on PATH.")
    else:
        print(f"[FOUND]   {name} -> {path}")
    return path


def run_command(args):
    start = time.time()
    try:
        result = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIMEOUT_SECONDS,
            stdin=subprocess.DEVNULL,
        )
        elapsed = time.time() - start
        return result.returncode, result.stdout.strip(), result.stderr.strip(), elapsed
    except subprocess.TimeoutExpired:
        return None, "", "TIMEOUT", time.time() - start


def report(label, code, stdout, stderr, elapsed):
    status = "OK" if code == 0 and stdout else "FAIL"
    print(f"\n[{status}] {label}  ({elapsed:.1f}s, exit={code})")
    print(f"  stdout: {stdout[:300] if stdout else '<empty>'}")
    if stderr:
        print(f"  stderr: {stderr[:300]}")
    return status == "OK"


def test_claude(claude_path):
    results = {}
    for model in CLAUDE_MODELS:
        args = [claude_path, "-p", PING_PROMPT, "--model", model, "--output-format", "json"]
        code, stdout, stderr, elapsed = run_command(args)
        text = stdout
        try:
            text = json.loads(stdout).get("result", stdout)
        except (json.JSONDecodeError, AttributeError):
            pass
        results[f"claude {model} ping"] = report(f"claude {model} ping", code, text, stderr, elapsed)

    args = [claude_path, "-p", HEBREW_PROMPT, "--model", CLAUDE_MODELS[0]]
    code, stdout, stderr, elapsed = run_command(args)
    results["claude hebrew"] = report("claude hebrew output", code, stdout, stderr, elapsed)
    return results


def test_agy_models(agy_path):
    code, stdout, stderr, elapsed = run_command([agy_path, "models"])
    report("agy models list", code, stdout, stderr, elapsed)


def test_agy_direct(agy_path):
    results = {}
    code, stdout, stderr, elapsed = run_command([agy_path, "-p", PING_PROMPT])
    results["agy ping (pipe)"] = report("agy ping via plain subprocess", code, stdout, stderr, elapsed)

    code, stdout, stderr, elapsed = run_command([agy_path, "-p", HEBREW_PROMPT])
    results["agy hebrew (pipe)"] = report("agy hebrew output via plain subprocess", code, stdout, stderr, elapsed)
    return results


def test_agy_pty(agy_path):
    try:
        from winpty import PtyProcess
    except ImportError:
        print("\n[SKIP] PTY fallback: pywinpty not installed (pip install pywinpty).")
        return {}

    start = time.time()
    proc = PtyProcess.spawn([agy_path, "-p", PING_PROMPT])
    chunks = []
    while proc.isalive() and time.time() - start < TIMEOUT_SECONDS:
        try:
            chunks.append(proc.read(4096))
        except EOFError:
            break
    elapsed = time.time() - start
    output = "".join(chunks).strip()
    ok = "PONG" in output.upper()
    print(f"\n[{'OK' if ok else 'FAIL'}] agy ping via PTY  ({elapsed:.1f}s)")
    print(f"  output: {output[:300] if output else '<empty>'}")
    return {"agy ping (pty)": ok}


def main():
    print(f"Python {sys.version.split()[0]} on {sys.platform}\n")
    claude_path = find_executable("claude")
    agy_path = find_executable("agy")

    results = {}
    if claude_path:
        results.update(test_claude(claude_path))
    if agy_path:
        test_agy_models(agy_path)
        results.update(test_agy_direct(agy_path))
        if not results.get("agy ping (pipe)"):
            results.update(test_agy_pty(agy_path))

    print("\n" + "=" * 50)
    print("SUMMARY")
    for name, ok in results.items():
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    print("=" * 50)
    print("Send the full output back to continue to step 2.")


if __name__ == "__main__":
    main()
