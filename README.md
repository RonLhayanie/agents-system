# agents-system

A personal multi-agent assistant that runs on your own Windows PC. A manager agent receives each request, routes it to specialist agents (strategist, researcher, critic, builder, QA, secretary), lets them consult each other under hard limits, and answers in your language. It runs on two consumer subscriptions (Claude Pro and Google AI Pro) through their command-line tools, so there are no API keys and no per-token billing.

It ships with a desktop app, a phone view (private, over Tailscale), a live map of which agent is working, per-agent memory, and a safe way to let agents touch your email, calendar and files: they read freely, and every send or edit waits for your approval on a card.

> Status: a working personal tool, built in the open. The UI and the agents' answers are in Hebrew by default (the UI also has English strings); code, config, logs and agent-to-agent messages are in English.

## Contents

- [Features](#features)
- [How a message flows](#how-a-message-flows)
- [The agents](#the-agents)
- [Requirements](#requirements)
- [Setup](#setup)
- [Running it](#running-it)
- [Phone access](#phone-access)
- [Connected apps and actions](#connected-apps-and-actions)
- [Builder and QA](#builder-and-qa)
- [Safety model](#safety-model)
- [Configuration](#configuration)
- [Project layout](#project-layout)
- [Tests](#tests)
- [Roadmap](#roadmap)

## Features

- **One entry point.** You talk to the manager. It answers simple things itself and hands the rest to a lead agent. You can also address an agent directly (`@critic`, `@researcher`).
- **Model routing.** Each task type maps to the cheapest model that does the job well, with a fallback (`config/routing.yaml`). Gemini handles fast lookups, research and routing; Claude handles strategy, critique, planning and code.
- **Agent-to-agent consultation with hard caps.** A lead can consult up to 2 other agents per round, 3 lead rounds, 3 agents per task. Consultants never consult. Limits are enforced in code.
- **Critic review for decisions.** Strategy, pricing and build plans go through the critic before you see them; the lead revises once if needed.
- **Memory you can read.** Plain Markdown in `memory/` (open it in Obsidian): profile, decisions, ideas, and lessons learned from your corrections (`/lesson` in chat).
- **Conversation history on disk.** Start a new chat without losing the old one; past conversations are listed and can be reopened or deleted.
- **Onboarding.** A five-step "let's get to know you" form builds `memory/profile.md`, which every agent reads. Nothing is written without your approval.
- **Live agent map.** See who is working, who consulted whom, which model, and how long.
- **Document-style answers.** Long answers get a bottom line first, headings and bordered tables. A small built-in Markdown renderer escapes all HTML, so model output cannot inject scripts.
- **Always on.** A supervisor restarts the server if it stops or stops answering; a daily backup keeps 14 days.
- **Phone view.** The same server, the same conversation, reached privately through Tailscale.

## How a message flows

1. The **manager** (a fast Gemini model) decides: answer directly, or hand to a lead agent, and whether the critic must review. A request about your own apps (mail, calendar, Drive) goes to the agent that holds access to that app.
2. The **lead** may consult up to 2 other agents per round (one layer: consultants never consult).
3. For decisions, the **critic** reviews the final draft; the lead revises once if needed.
4. Hard caps in code: 3 lead rounds, 3 agents per task. Memory is saved once, from the final answer.
5. The answer is streamed to the UI; the agent map updates live.

## The agents

| Agent | Role | Default model class |
|-------|------|---------------------|
| Manager | Single entry point, routing, final answer | fast Gemini |
| Strategist | Business advisor: idea evaluation, pricing, prioritization. Honest by design, risk versus chance, clear verdict | Claude Opus |
| Researcher | Finds and verifies facts with sources: markets, competitors, prices, tools | Gemini Pro |
| Critic | Red team: finds the reason a plan fails before reality does | Claude Opus |
| Builder | Plans before coding, then implements on a branch in an allow-listed project | Claude Opus (plan), Sonnet (code) |
| QA | Tests your web apps end to end in a real browser and reports bugs | Claude Sonnet / Opus |
| Secretary | Everyday work in your apps: email, calendar, Drive, Docs, Sheets, Slides, Spotify. Prepares actions for approval | Claude Sonnet |

Each agent is a Markdown playbook in `agents/`. Rules learned from your corrections live in `agents/lessons/`. Rules every agent follows are in `config/principles.md` (honesty, market-anchored pricing, plan before code, cost awareness, language).

## Requirements

- Windows 10 or 11 (the desktop window uses the Edge WebView2 runtime already in Windows 11).
- Python 3.10 or newer.
- **Claude Code CLI** (`claude`), signed in with a Claude Pro (or higher) account.
- **Google Antigravity CLI** (`agy`), signed in with a Google AI Pro account.
- Python packages: `pyyaml` (required), `pywebview` (desktop window), `pypdf` (reading PDF uploads, optional), `playwright` with Chromium (QA agent, optional).
- Optional: [Tailscale](https://tailscale.com/download) for phone access.

Check your engines first:

```powershell
python check_engines.py
```

## Setup

```powershell
git clone https://github.com/RonLhayanie/agents-system.git
cd agents-system
pip install -r requirements.txt
pip install pywebview pypdf          # desktop window, PDF uploads
python set_password.py               # password for the phone view (10+ characters)
```

Optional, for the QA agent:

```powershell
pip install playwright
playwright install chromium
```

On first launch the app opens the onboarding form. Fill it in so the agents know who they work for.

## Running it

| Goal | Command |
|------|---------|
| Desktop app | double-click `Agents.bat`, or `python app.py` |
| Terminal chat with the manager | `python chat.py` |
| Terminal chat with one agent | `python chat.py strategist` |
| Server only (hidden, for phone) | `Server.bat`, or `python server.py` |
| Start with Windows, auto-restart | `powershell -ExecutionPolicy Bypass -File install_autostart.ps1` |
| Remove autostart | the same script with `-Remove` |
| Restart after an update | `.\Restart.bat` (restarts the supervisor and the server, waits for `/api/health`) |

The server binds to `127.0.0.1:8765`. `supervisor.py` checks every few seconds and restarts it within seconds if it stops or stops answering (log: `logs/supervisor.log`).

## Phone access

The desktop window and the phone are two views of the same local server. The phone reaches it through Tailscale, a private network between your own devices; nothing is exposed to the internet.

1. Install Tailscale on the PC and the phone and sign in to the same account.
2. Run `python set_password.py`.
3. Start the server (`Server.bat`) and publish it to your tailnet only: `tailscale serve --bg 8765`.
4. Open the printed `https://<pc-name>.<tailnet>.ts.net` address on the phone and add it to the home screen.

Full steps: [docs/phone-access.md](docs/phone-access.md). The PC must be awake for the phone to work (set sleep to "never" or run the server on an always-on machine).

## Connected apps and actions

Agents can use the apps connected to your Claude account (Gmail, Calendar, Drive, Docs, Sheets, Slides, Spotify).

- **Settings > Connections:** choose which agents may use each app.
- **Reading** happens on its own, with read-only tools allowed by name.
- **Writing is only proposed.** Sending, creating and editing show a card with the exact details and Approve / Cancel. Approving takes two taps, runs that one tool and nothing else (`engine/actions.py`), and shows a plain result with a link to open the item.
- **Never possible, even with approval:** deleting, trashing, sharing, forwarding, running SQL. Every tool that is not allowed is denied by name (`engine/connector_tools.py`).
- Proposals expire after 24 hours.
- **Menu > Action log:** every proposal, approval, result, access change and Builder decision (`logs/actions.jsonl`).

## Builder and QA

**Builder.** Plans first, then implements in a project listed in `config/projects.yaml`. Hard limits live in `config/builder_policy.yaml` and are enforced in code (`engine/guard.py` runs before every tool call, `engine/builder.py` checks the final diff), not by instructions to the model:

- works only on a branch with the prefix `agents/`; never pushes to `main` or production
- only allow-listed shell commands, matched by prefix; no command chaining characters
- cannot touch `.env*`, keys, `.git/`, `.github/`, `node_modules/` or paths marked protected
- no deletes, no SQL against a live database
- stops after a timeout (30 minutes by default)
- production merge only through your approval button

**QA.** Writes test scenarios from an app's code, runs them in a real browser against a preview deployment (Playwright), reads screenshots and writes a report. App configs live in `qa/apps/`; run with `python qa_run.py`.

## Safety model

- **Secrets stay local.** `config/server.yaml`, `config/secrets.yaml`, `.env*`, `memory/`, `logs/`, `backups/` and `runtime/` are git-ignored. Agents never read or print secret files.
- **Human in the loop.** Nothing is sent, created or deployed without an explicit approval.
- **Limits in code.** Round caps, tool deny lists, builder guard and path protection are enforced by Python, not by prompts.
- **Private by default.** The server listens on localhost; phone access goes through Tailscale with a password and session cookie.
- **Safe rendering.** All model output is escaped before display.
- Long tool allow/deny lists are written to a settings file under `runtime/` to stay under the Windows command-line length limit.

## Configuration

| File | Purpose |
|------|---------|
| `config/routing.yaml` | task types, models, fallbacks, default task type per agent, limits, language |
| `config/models.md` | model strengths, weaknesses and when to use each |
| `config/principles.md` | rules every agent loads before every task |
| `config/projects.yaml` | projects the builder may work on (path, repo, allowed commands, protected paths) |
| `config/builder_policy.yaml` | the builder's hard limits |
| `config/server.yaml` | server settings and password hash (git-ignored, created by `set_password.py`) |

To override the model for one message, write it in the message (for example `@opus`).

## Project layout

```
app.py, Agents.bat        desktop app (pywebview) and launcher
server.py, Server.bat     local web server (also used by the phone)
supervisor.py             keeps server.py running
install_autostart.ps1     start at login, with the supervisor
Restart.bat, restart.ps1  restart everything and wait for health
chat.py, cli.py           terminal chat

engine/
  providers.py            wrappers for `claude -p` and `agy -p`
  router.py               task type -> model, fallback, logs/runs.jsonl
  agent.py                one agent: playbook + lessons + knowledge + memory -> answer
  orchestrator.py         manager: routing, consultations, critic review, limits
  app_backend.py          bridge between the UI and the engine (threaded, event stream)
  web_server.py           HTTP server, SSE events, login, API
  memory.py               Markdown memory vault
  conversations.py        conversation history on disk
  profile.py              onboarding form -> memory/profile.md
  documents.py            text extraction from uploaded files
  connectors.py           app grants, read tools, proposable actions, deny lists
  connector_tools.py      full tool inventory per connected app
  actions.py              proposed actions, approval, execution, action log
  builder.py, guard.py    builder flow and its hard limits
  qa/                     QA pipeline and Playwright browser layer
  backup.py               daily zip backup (14 days kept)
  quota.py                subscription usage

ui/                       vanilla JS interface (index.html, app.js, i18n.js, onboarding.js, markdown.js, style.css)
agents/                   agent playbooks; agents/lessons/ holds rules learned from corrections
knowledge/                per-agent reference files
config/                   routing, principles, projects, builder policy
evals/, run_evals.py      fixed test cases per agent
qa/                       QA app configs and fixtures
tests/                    test scripts
docs/                     plans and phone-access guide
```

## Tests

Plain Python scripts, no test framework needed. Most make no model calls.

```powershell
python tests\test_engine.py          # engine and router
python tests\test_orchestrator.py    # routing, consultation limits
python tests\test_web.py             # web access
python tests\test_backend.py         # app bridge
python tests\test_phone.py           # phone access and UI (no model calls)
python tests\test_builder.py         # builder limits and git flow (no model calls)
python tests\test_connectors.py      # connectors, actions, backup
python tests\test_direct.py          # direct conversations with one agent
python tests\test_profile.py         # onboarding and profile
python tests\test_window.py          # real desktop window
python run_evals.py strategist       # fixed evaluation cases for an agent
```

`overnight_runner.py` lets Claude run the test scripts in this folder while you are away (Ctrl+C to stop).

## Roadmap

- WhatsApp and Telegram as extra interfaces
- Morning briefing and phone reminders
- Global hotkey, nightly board review, ideas inbox
- Task board and project rooms
- Voice input and chat search

## License

No license has been chosen yet. All rights reserved until one is added.
