# Step 5 plan: desktop app

Written 2026-12-09 at night while Ron was asleep. Decisions taken without him are marked (DECIDED ALONE)
so he can review and reverse them.

## Goal
A real Windows window (not a browser tab, not a terminal) with:
- Hebrew chat, right-to-left, that renders the agents' formatting properly.
- A live map of the agents: who is working, who consulted whom, which model, how long.
- Same engine as chat.py (orchestrator, memory, lessons). No new logic in the UI.

## Stack (DECIDED ALONE)
- pywebview: native window using the Edge WebView2 already in Windows 11. Python stays the only backend language.
- UI: one HTML file, one CSS file, one JS file. No framework, no build step, no CDN (works offline, nothing to install).
- Markdown: a small built-in renderer (bold, headers, lists, code, links). Escapes all HTML first, so model output cannot inject scripts.

## Structure
- app.py                launches the window
- engine/app_backend.py the bridge: runs the orchestrator in a background thread, streams step events to the UI
- ui/index.html, ui/style.css, ui/app.js
- Agents.bat            double-click launcher without a console window (pythonw)

## UI layout (DECIDED ALONE)
- Right (main): chat. Messages right-to-left, code blocks left-to-right. Enter sends, Shift+Enter is a new line.
- Left (side panel): agent map (manager in the center, agents around it). A node pulses while that agent works,
  the line from the lead to a consulted agent lights up, the model name and seconds appear under the node.
- Under the map: the step log (same lines chat.py prints).
- Top bar: who to talk to (manager or a single agent), model override (auto or a model key), open memory folder.
- Saved ideas, decisions and lessons appear as small notes under the answer.
- /lesson <text> works in the input box like in chat.py.

## Not in v1 (from the agreed v2 list)
Global hotkey, nightly board review, ideas inbox, CFO agent.

## Tests
- test_step5_backend.py: the bridge without a window (events, JSON-safety, direct question end to end).
- test_step5_ui.py: opens the real window for a few seconds, checks the page loaded, the map has all agents,
  the markdown renderer escapes HTML, then closes it.
- JS markdown renderer unit-tested separately.
