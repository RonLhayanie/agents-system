# Overnight report, 2026-12-09

All five build steps are done and tested on Ron's PC. Work ran 03:20-03:55 while Ron slept.

## How to start
- Double-click `Agents.bat` in `C:\Projects\agents-system` (tip: right-click > Send to > Desktop to get a shortcut).
- Or `python app.py`. Terminal chat still works: `python chat.py`.

## What was built tonight
1. Desktop app (step 5): native window, Hebrew right-to-left chat, live agent map (a node pulses while that
   agent works, the line to a consulted agent lights up, model and seconds under each node), step log,
   selector for manager or a single agent, model override, "open memory" button, `/lesson` in the input box.
2. Claude agents can now search and read web pages (read-only: no shell, no file writes).
3. No wasted first draft when the lead consults (first round 30s -> 15s).
4. Consultants run in parallel when the lead asks two at once.
5. Researcher and strategist playbooks: research budget, verify only the facts the verdict depends on.

## Independent code review
A separate agent that had not seen the code reviewed everything. All confirmed findings were fixed and re-tested:

| Severity | Finding | Fix |
|---|---|---|
| Critical | A crafted link in model or web text could inject JavaScript into the app | Links rendered in a single pass, quotes and brackets excluded from URLs; 5 attack cases tested |
| High | Runner allowed any `test_*.py`, so any new script could run | Explicit allowlist (takes effect when the runner restarts) |
| High | Runner crashed on malformed job files | Every job isolated, bad files reported, half-written files never picked up |
| High | On Windows a timed-out `claude` call could hang the app forever | Whole process tree killed on timeout |
| High | Under `Agents.bat` every model call would flash a console window | Child processes never open a window |
| Medium | A wrong type in the agent's memory JSON could write one-letter lines into decisions/lessons or lose the answer | Strict type checks, malformed entries skipped |
| Medium | A lead asking for an unavailable agent could send "checking, will answer next round" as the final answer | One extra round without consultation |
| Medium | `"review": "false"` from the router counted as true (extra Opus calls) | Only a real `true` triggers review |
| Medium | The same consultant could be called twice in one round | Deduplicated |
| Low | Hebrew idea slugs all became one file; JSON with trailing text misrouted; shared temp prompt file | Hashed slugs, robust JSON parse, per-call temp file |

## Test results on the PC (final run)
- Engine (test_step2): 5/5. Haiku now ~10s (was 16s).
- Web access (test_web): 2/2.
- Orchestrator (test_step4): 7/7. Full idea evaluation ~7 minutes.
- App bridge (test_step5_backend): 11/11.
- Real window (test_step5_ui): 9/9, including a real question answered through the UI and no JavaScript errors.
- Strategist evals on Opus (run_evals): 5/5. Sharper than yesterday: named the Financial Information Services Law
  license in the open-banking trap, and health-data privacy for the dental-clinic idea.
- Memory and lessons: byte-for-byte unchanged by tonight's tests (checked with checksums).

## Honest limits and open points
1. I could not see the window. A full-screen screenshot was blocked, correctly: it could capture other windows.
   Everything behind the UI is tested, but look at it yourself and tell me what to change.
2. A full idea evaluation takes ~7 minutes. Most of it is the researcher (Gemini Neon High browsing, ~3.5 min);
   the research budget in its playbook did not shorten it. Option: run consultations on gemini-4-neon-medium.
   That is faster but may be shallower; worth one comparison run before deciding.
3. Antigravity (`agy -p`) runs with its own default tool permissions while reading the web. Claude agents are
   restricted to read-only; agy's defaults in print mode were not verified.
4. `quota_exhausted` is detected and logged, but fallback happens on any failure, not specially on quota.

## Cleanup for Ron
- Stop the runner (Ctrl+C in its window). If you keep using it, restart it so the new allowlist applies.
- Delete these leftovers (I have no delete permission): `test_web_debug.py` in the project,
  and `agents-system.zip`, `patch.zip` in `C:\Projects`.
- `runner/queue/012_test_step3.skipped`: a test I pulled because it writes to memory. Safe to delete.
