"""
Routes a task to a model using config/routing.yaml, falls back on failure, and logs every attempt.
"""

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import yaml

from engine.providers import CLAUDE_ALLOWED_TOOLS, PROVIDERS

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "routing.yaml"
LOG_PATH = ROOT / "logs" / "runs.jsonl"
WORK_DIR = ROOT / "runtime"


@dataclass
class Attempt:
    model_key: str
    ok: bool
    duration: float
    error: str
    quota_exhausted: bool


@dataclass
class RouteResult:
    ok: bool
    text: str
    model_key: str
    fallback_used: bool
    attempts: list = field(default_factory=list)


class Router:
    def __init__(self, config_path=CONFIG_PATH):
        config = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
        self.tasks = config["task_types"]
        self.models = config["models"]
        self.agents = config.get("agents", {})
        self.limits = config.get("limits", {})
        WORK_DIR.mkdir(exist_ok=True)
        LOG_PATH.parent.mkdir(exist_ok=True)

    def chain_for(self, task_type):
        if task_type not in self.tasks:
            raise KeyError(f"unknown task type '{task_type}'. Known: {', '.join(self.tasks)}")
        task = self.tasks[task_type]
        return [task["model"], task["fallback"]]

    def agent_task(self, agent_name):
        if agent_name not in self.agents:
            raise KeyError(f"agent '{agent_name}' has no task type in routing.yaml 'agents'")
        return self.agents[agent_name]

    def run(self, task_type, prompt, model=None, on_delta=None, extra_tools=None, only_tools=None):
        """extra_tools: connector tools the agent may use next to web search. Only Claude can use them, so the
        chain is narrowed to Claude models (with claude-sonnet as a last resort when the task's chain has none).
        only_tools: the complete tool list, without web search (used to run one approved action).
        Every connector tool not allowed here is explicitly denied (see connectors.denied_except)."""
        from engine import connectors
        chain = [model] if model else self.chain_for(task_type)
        tools = None
        allowed = list(only_tools or extra_tools or [])
        if allowed:
            chain = [k for k in chain if self.models.get(k, {}).get("provider") == "claude"] or ["claude-sonnet"]
            tools = ",".join(allowed) if only_tools else ",".join([CLAUDE_ALLOWED_TOOLS] + allowed)
        return self.run_chain(chain, prompt, task_type, on_delta, tools=tools,
                              disallowed=connectors.denied_except(allowed))

    def run_chain(self, chain, prompt, task_type="manual", on_delta=None, cwd=None, tools=None, add_dirs=None,
                  disallowed=None):
        attempts = []
        for index, key in enumerate(chain):
            if key not in self.models:
                attempts.append(Attempt(key, False, 0.0, "unknown model key", False))
                continue

            spec = self.models[key]
            extra = {"disallowed": disallowed} if disallowed and spec["provider"] == "claude" else {}
            result = PROVIDERS[spec["provider"]](spec["id"], prompt, str(cwd or WORK_DIR), on_delta,
                                                 tools=tools, add_dirs=add_dirs, **extra)
            attempt = Attempt(key, result.ok, round(result.duration, 1), result.error[:500], result.quota_exhausted)
            attempts.append(attempt)
            self._log(task_type, attempt, index > 0)

            if result.ok:
                return RouteResult(True, result.text, key, index > 0, attempts)

        self.last_failure = attempts
        return RouteResult(False, "", "", len(chain) > 1, attempts)

    def _log(self, task_type, attempt, is_fallback):
        entry = {
            "time": datetime.now().isoformat(timespec="seconds"),
            "task_type": task_type,
            "model_key": attempt.model_key,
            "model_id": self.models.get(attempt.model_key, {}).get("id"),
            "ok": attempt.ok,
            "fallback": is_fallback,
            "duration": attempt.duration,
            "quota_exhausted": attempt.quota_exhausted,
            "error": attempt.error,
        }
        with LOG_PATH.open("a", encoding="utf-8") as log:
            log.write(json.dumps(entry, ensure_ascii=False) + "\n")
