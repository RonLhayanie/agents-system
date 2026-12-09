# agents-system

Personal multi-agent system for Ron. Runs locally on Windows, uses Claude Pro and Google AI Pro subscriptions.

## Start
- Desktop app: double-click `Agents.bat` (or `python app.py`).
- Terminal: `python chat.py` (manager) or `python chat.py strategist` (one agent).

## How a message flows
1. Manager (Gemini Hydrogen) decides: answer directly, or hand to a lead agent, and whether the critic must review.
2. The lead may consult up to 2 other agents per round (one layer: consultants never consult).
3. For decisions (strategy, pricing, build plans) the critic reviews the final draft; the lead revises once if needed.
4. Hard caps in code: 3 lead rounds, 3 agents per task. Memory is saved once, from the final answer.

## Layout
- app.py, Agents.bat     desktop app (pywebview) and launcher
- ui/                    index.html, style.css, app.js, markdown.js (safe renderer, escapes all HTML)
- chat.py                terminal chat
- engine/providers.py    wrappers for `claude -p` (stdin, JSON, web read-only) and `agy -p`
- engine/router.py       task type -> model, fallback, logs/runs.jsonl
- engine/agent.py        one agent: playbook + lessons + knowledge + memory -> answer + memory block
- engine/orchestrator.py manager: routing, consultations, critic review, limits
- engine/app_backend.py  bridge between the UI and the engine (threaded, event stream)
- engine/memory.py       Markdown memory vault (open memory/ in Obsidian)
- config/models.md       model strengths, weaknesses, when to use each
- config/routing.yaml    task types, models, fallbacks, agents, limits, language
- config/principles.md   rules every agent follows
- agents/                playbooks; agents/lessons/ rules learned from Ron (/lesson in chat)
- knowledge/             per-agent reference files
- evals/, run_evals.py   fixed test cases per agent
- overnight_runner.py    lets Claude run this folder's test scripts while Ron is away (Ctrl+C to stop)
- docs/                  plans

## Tests
tests\test_engine.py (engine), tests\test_orchestrator.py (orchestrator), tests\test_web.py (web access),
tests\test_backend.py (app bridge), tests\test_window.py (real window), tests\test_phone.py (phone access, no model calls), tests\test_builder.py (builder limits and git flow, no model calls), run_evals.py strategist.

## Build steps
1. Engine check                                      <- passed 2026-12-09
2. Engine wrappers + router                          <- passed 2026-12-09
3. One agent end to end with memory                  <- passed 2026-12-09
4. Agent-to-agent consultation with round limits     <- passed 2026-12-09
5. Desktop app: chat + live agent map                <- passed 2026-12-09

## Next (v2)
Global hotkey, nightly board review, ideas inbox, CFO agent.
