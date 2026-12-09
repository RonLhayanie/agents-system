"""
Check live answer streaming from Claude Code on this PC (cheap: Haiku, one call).

    python tests\test_stream.py
"""

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))

import sys
import time

from engine.agent import _answer_stream
from engine.providers import run_claude
from engine.router import WORK_DIR

PROMPT = (
    "Reply in exactly this format and nothing else:\n"
    "<answer>שלום רון, זו בדיקה של כתיבה בזמן אמת. אחת, שתיים, שלוש, ארבע, חמש.</answer>\n"
    "<memory>{}</memory>"
)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    WORK_DIR.mkdir(exist_ok=True)
    updates = []
    start = time.time()
    result = run_claude("claude-haiku-5-5", PROMPT, str(WORK_DIR),
                        on_delta=_answer_stream(lambda text: updates.append((round(time.time() - start, 1), text))))
    print(f"ok={result.ok} duration={result.duration:.1f}s error={result.error[:200]}")
    print(f"live updates: {len(updates)}")
    for when, text in updates[:3] + updates[-1:]:
        print(f"  {when}s  {text}")
    streamed = len(updates) >= 2
    print(f"\n[{'PASS' if result.ok else 'FAIL'}] answer received")
    print(f"[{'PASS' if streamed else 'INFO'}] streamed live" if streamed else
          "[INFO] no live updates: the app falls back to the normal mode, answers still work")


if __name__ == "__main__":
    main()
