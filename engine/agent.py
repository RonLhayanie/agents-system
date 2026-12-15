"""
One agent. Two ways to call it:

- ask():     answers Ron in Hebrew, returns a memory block (ideas, decisions, lessons, assessment, consult requests).
- consult(): answers another agent in English. No memory writes, no Hebrew.

Memory updates are parsed on every ask() but only written when commit() is called,
so the orchestrator can run several drafts and save only the final one.
"""

import json
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from engine import actions, connectors, memory, settings

ROOT = Path(__file__).resolve().parent.parent
AGENTS_DIR = ROOT / "agents"
LESSONS_DIR = AGENTS_DIR / "lessons"
KNOWLEDGE_DIR = ROOT / "knowledge"
PRINCIPLES_PATH = ROOT / "config" / "principles.md"
HISTORY_TURNS = 6
KNOWLEDGE_LIMIT_CHARS = 30000
MAX_CONSULTS_PER_ROUND = 2

ANSWER_PROTOCOL = """\
## Output format (mandatory)
Reply in exactly two blocks:

<answer>
Your answer to Ron, in natural fluent Hebrew. Short and direct.
Code, commands, file names and technical terms stay in English.
A long answer (more than about 8 lines) opens with one paragraph that is the bottom line, then short
sections with ### headings. Comparisons go in a table. A short answer is just the answer, no headings.
</answer>
<memory>
A JSON object, in English, with these keys (use empty lists / null when nothing applies):
  "save_ideas": list of {"slug": "kebab-case-english", "content": "full Markdown file in English, following the idea template"}.
                Use it when Ron describes a new idea, or when you meaningfully update an existing one
                (reuse its slug and send the complete updated file).
  "decisions":  list of one-line strings. Only decisions Ron actually made, not your advice.
  "lessons":    list of one-line, general rules for yourself. Only when Ron corrected you or told you how
                he wants something done. Write the rule, not the story.
  "profile_facts": list of one-line facts, written in Hebrew, about Ron's work and life that belong in his profile and
                are NOT already in "About Ron": a new client, a project he finished, a price he now charges,
                a new goal or skill. Only facts Ron stated himself, never your advice. Usually empty.
                Ron approves each one with a button before it is added.
  "assessment": null, or when you evaluated an idea or plan:
                {"verdict": "go" | "conditional" | "no_go" | "holds" | "holds_with_fixes" | "does_not_hold",
                 "score": number or null, "key_risks": ["short english phrase", ...]}
{consult_key}</memory>"""

CONSULT_KEY = """\
  "consult":    list of up to 2 {"agent": "<name>", "question": "specific question in English"}.
                Available agents: {agents}.
                Ask only when you need facts or a review you cannot produce well yourself
                (e.g. researcher for market data and prices).
                IMPORTANT: if you consult, do NOT write the full answer now. Put one short line in <answer>
                (e.g. "בודק נתוני שוק לפני תשובה") and leave the other keys empty. You will get their replies
                and write the complete answer in the next round.
"""

CONSULT_PROTOCOL = """\
## Output format
You are answering another agent, not Ron. Write in English, concise and structured.
Separate facts (with sources) from estimates. Say clearly what you do not know.
No <answer> or <memory> blocks."""


@dataclass
class AgentReply:
    ok: bool
    text: str
    model_key: str
    fallback_used: bool
    duration: float = 0.0
    data: dict = None
    assessment: dict = None
    consult: list = field(default_factory=list)
    consult_requested: bool = False
    saved_files: list = field(default_factory=list)
    saved_decisions: list = field(default_factory=list)
    saved_lessons: list = field(default_factory=list)
    warning: str = ""
    profile_facts: list = field(default_factory=list)
    proposed_actions: list = field(default_factory=list)
    attempts: list = field(default_factory=list)


class Agent:
    def __init__(self, name, router):
        path = AGENTS_DIR / f"{name}.md"
        if not path.exists():
            raise FileNotFoundError(f"no agent definition at {path}")
        self.name = name
        self.router = router
        self.definition = path.read_text(encoding="utf-8")
        self.task_type = router.agent_task(name)
        self.lessons_path = LESSONS_DIR / f"{name}.md"

    # ---------- context ----------

    def lessons(self):
        return self.lessons_path.read_text(encoding="utf-8") if self.lessons_path.exists() else "(none yet)"

    def add_lessons(self, items):
        items = [i.strip() for i in items if isinstance(i, str) and i.strip()]
        if not items:
            return []
        LESSONS_DIR.mkdir(parents=True, exist_ok=True)
        if not self.lessons_path.exists():
            self.lessons_path.write_text(f"# Lessons: {self.name}\n\n", encoding="utf-8")
        with self.lessons_path.open("a", encoding="utf-8") as f:
            for item in items:
                f.write(f"- {date.today().isoformat()}: {item}\n")
        return items

    def knowledge(self):
        folder = KNOWLEDGE_DIR / self.name
        if not folder.exists():
            return "(none)"
        files = sorted(folder.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
        parts, total = [], 0
        for path in files:
            text = path.read_text(encoding="utf-8")
            if total + len(text) > KNOWLEDGE_LIMIT_CHARS:
                break
            parts.append(f"### {path.stem}\n{text}")
            total += len(text)
        return "\n\n".join(parts) or "(none)"

    def _base_sections(self):
        return [
            f"You are the {self.name} agent in Ron's personal agent system. Today is {date.today().isoformat()}.",
            PRINCIPLES_PATH.read_text(encoding="utf-8"),
            f"## Your playbook\n{self.definition}",
            f"## Lessons you learned from Ron (follow them)\n{self.lessons()}",
            f"## Your knowledge library\n{self.knowledge()}",
            f"## About Ron\n{memory.profile()}",
            f"## Recent decisions\n{memory.decisions()}",
        ] + [note for note in (connectors.prompt_note(self.name), settings.language_note()) if note]

    # ---------- answering Ron ----------

    def build_prompt(self, message, history, extra_context="", consult_agents=None):
        recent = history[-HISTORY_TURNS:]
        conversation = "\n\n".join(f"Ron: {turn['user']}\nAssistant: {turn['agent']}" for turn in recent)

        consult_key = ""
        if consult_agents:
            consult_key = CONSULT_KEY.replace("{agents}", ", ".join(consult_agents))

        sections = self._base_sections() + [
            f"## Saved ideas\n{memory.ideas_context()}",
            f"## Idea file template\n{memory.template()}",
            f"## Conversation so far\n{conversation or '(new conversation)'}",
        ]
        if extra_context:
            sections.append(f"## Input from other agents (use it, cite it, resolve conflicts openly)\n{extra_context}")
        sections += [
            ANSWER_PROTOCOL.replace("{consult_key}", consult_key),
            f"## Ron's new message\n{message}",
        ]
        return "\n\n".join(sections)

    def ask(self, message, history, model=None, apply_memory=True, extra_context="", consult_agents=None,
            on_answer_text=None):
        """on_answer_text(text) receives the Hebrew answer as it is being written (Claude models only)."""
        prompt = self.build_prompt(message, history, extra_context, consult_agents)
        on_delta = _answer_stream(on_answer_text) if on_answer_text else None
        result = self.router.run(self.task_type, prompt, model=model, on_delta=on_delta,
                                 extra_tools=connectors.tools_for(self.name))
        duration = sum(a.duration for a in result.attempts)
        if not result.ok:
            return AgentReply(False, "", "", result.fallback_used, duration, attempts=result.attempts)

        answer, block = _split(result.text)
        reply = AgentReply(True, answer, result.model_key, result.fallback_used, duration, attempts=result.attempts)

        data = _parse_block(block, reply)
        if data is None:
            return reply
        reply.data = data
        reply.profile_facts = [f.strip() for f in _list(data.get("profile_facts"))
                               if isinstance(f, str) and f.strip() and len(f) <= 300][:3]
        reply.proposed_actions = actions.clean(self.name, data.get("actions"))
        assessment = data.get("assessment")
        reply.assessment = assessment if isinstance(assessment, dict) else None
        if consult_agents:
            seen, requests = set(), []
            for c in _list(data.get("consult")):
                if isinstance(c, dict) and c.get("agent") in consult_agents and c["agent"] not in seen \
                        and isinstance(c.get("question"), str) and c["question"].strip():
                    seen.add(c["agent"])
                    requests.append(c)
            reply.consult = requests[:MAX_CONSULTS_PER_ROUND]
            reply.consult_requested = bool(_list(data.get("consult")))

        if apply_memory:
            self.commit(reply)
        return reply

    def commit(self, reply):
        """Write the memory updates from a final reply. Malformed entries are skipped, never fatal."""
        data = reply.data or {}
        try:
            for idea in _list(data.get("save_ideas")):
                if isinstance(idea, dict) and isinstance(idea.get("slug"), str) \
                        and isinstance(idea.get("content"), str) and idea["slug"].strip() and idea["content"].strip():
                    reply.saved_files.append(memory.save_idea(idea["slug"], idea["content"]))

            decisions = [d for d in _list(data.get("decisions")) if isinstance(d, str) and d.strip()]
            memory.append_decisions(decisions)
            reply.saved_decisions = decisions
            reply.saved_lessons = self.add_lessons([l for l in _list(data.get("lessons")) if isinstance(l, str)])
        except OSError as exc:
            reply.warning = f"memory not fully saved: {exc}"

    # ---------- answering another agent ----------

    def consult(self, asked_by, question, ron_message, draft="", model=None):
        sections = self._base_sections() + [
            f"## Context\nRon asked the {asked_by} agent:\n{ron_message}",
        ]
        if draft:
            sections.append(f"## The {asked_by} agent's current draft (in Hebrew)\n{draft}")
        sections += [
            CONSULT_PROTOCOL,
            f"## Question from the {asked_by} agent\n{question}",
        ]
        result = self.router.run(self.task_type, "\n\n".join(sections), model=model,
                                 extra_tools=connectors.tools_for(self.name))
        duration = sum(a.duration for a in result.attempts)
        return AgentReply(result.ok, result.text, result.model_key, result.fallback_used, duration,
                          attempts=result.attempts)


def _answer_stream(callback):
    """Turn raw streamed text into the visible part only: what is inside <answer>, without the memory block."""
    def on_delta(raw):
        start = raw.find("<answer>")
        if start < 0:
            return
        text = raw[start + len("<answer>"):]
        end = text.find("</answer>")
        callback((text if end < 0 else text[:end]).strip())
    return on_delta


def _list(value):
    """Model output may put a string where a list belongs; treat anything but a list as empty."""
    return value if isinstance(value, list) else []


def _split(text):
    answer = re.search(r"<answer>(.*?)</answer>", text, re.DOTALL)
    block = re.search(r"<memory>(.*?)</memory>", text, re.DOTALL)
    block_text = block.group(1).strip() if block else ""
    if answer:
        return answer.group(1).strip(), block_text
    cleaned = re.sub(r"<memory>.*?</memory>", "", text, flags=re.DOTALL).strip()
    return cleaned, block_text


def _parse_block(block, reply):
    if not block:
        reply.warning = "agent returned no memory block"
        return None
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", block.strip())
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        reply.warning = "memory block was not valid JSON; nothing saved"
        return None
    if not isinstance(data, dict):
        reply.warning = "memory block was not a JSON object; nothing saved"
        return None
    return data
