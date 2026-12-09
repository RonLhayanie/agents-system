"""
Step 2 check: every provider path works through the router, and fallback triggers on failure.

    python tests\test_engine.py
"""

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))

import sys

from engine.router import Router

HEBREW_PROMPT = "Answer in one short Hebrew sentence: what is 2 + 2?"
PING_PROMPT = "Reply with exactly the word PONG and nothing else."


def check(name, result, expect_model=None, expect_fallback=None):
    passed = result.ok
    if expect_model is not None:
        passed = passed and result.model_key == expect_model
    if expect_fallback is not None:
        passed = passed and result.fallback_used == expect_fallback

    print(f"\n[{'PASS' if passed else 'FAIL'}] {name}")
    for attempt in result.attempts:
        status = "ok" if attempt.ok else f"failed: {attempt.error[:150]}"
        print(f"  {attempt.model_key:<22} {attempt.duration:>6}s  {status}")
    if result.ok:
        print(f"  answer: {result.text[:200]}")
    return passed


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    router = Router()
    results = []

    results.append(check(
        "routing: quick_lookup -> gemini-fast (Hydrogen)",
        router.run("quick_lookup", HEBREW_PROMPT),
        expect_model="gemini-fast",
    ))
    results.append(check(
        "forced: claude-haiku through Claude Code",
        router.run("classify", PING_PROMPT, model="claude-haiku"),
        expect_model="claude-haiku",
    ))
    results.append(check(
        "forced: claude-sonnet through Claude Code",
        router.run("write_text", PING_PROMPT, model="claude-sonnet"),
        expect_model="claude-sonnet",
    ))
    results.append(check(
        "forced: claude-opus-via-agy (Claude on the Google quota)",
        router.run("strategy", PING_PROMPT, model="claude-opus-via-agy"),
        expect_model="claude-opus-via-agy",
    ))

    router.models["broken-model"] = {"provider": "agy", "id": "no-such-model-id"}
    results.append(check(
        "fallback: broken primary -> gemini-fast",
        router.run_chain(["broken-model", "gemini-fast"], PING_PROMPT, task_type="fallback_test"),
        expect_model="gemini-fast",
        expect_fallback=True,
    ))

    print("\n" + "=" * 50)
    print(f"{sum(results)}/{len(results)} passed")
    print("Each run is also logged in logs/runs.jsonl")


if __name__ == "__main__":
    main()
