"""
Check that Claude agents can read the web (WebSearch and WebFetch) through the router.
Some sites block automated readers; example.com and a plain search are used as stable targets.

    python tests\test_web.py
"""

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))

import sys

from engine.router import Router

CHECKS = [
    ("WebFetch", "Use the WebFetch tool to open https://example.com and reply with the page title only. "
                 "If you could not open it, reply exactly: COULD NOT OPEN.",
     lambda text: "example domain" in text.lower()),
    ("WebSearch", "Use the WebSearch tool to search for 'Anthropic Claude' and reply with one result URL only. "
                  "If you could not search, reply exactly: COULD NOT SEARCH.",
     lambda text: "http" in text.lower() and "could not" not in text.lower()),
]


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    router = Router()
    passed = 0
    for name, prompt, check in CHECKS:
        result = router.run("write_text", prompt, model="claude-sonnet")
        ok = result.ok and check(result.text)
        passed += ok
        took = sum(a.duration for a in result.attempts)
        print(f"[{'PASS' if ok else 'FAIL'}] {name} ({took:.0f}s): {result.text[:150]}")
    print(f"\n{passed}/{len(CHECKS)} passed")


if __name__ == "__main__":
    main()
