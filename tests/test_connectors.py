"""
Tests engine/connectors.py and how connector tools reach the agents (no real Claude calls).

    python tests\\test_connectors.py
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine import connectors, memory
from engine.router import Router

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))


LIST_OUTPUT = """claude.ai Claude Docs: https://api.anthropic.com/v1/pages/mcp - √ Connected
claude.ai Google Calendar: https://calendarmcp.googleapis.com/mcp/v1 - √ Connected
claude.ai Slack: https://mcp.slack.com/mcp - ! Needs authentication
claude.ai Gmail: https://gmailmcp.googleapis.com/mcp/v1 - √ Connected
claude.ai Supabase: https://mcp.supabase.com/mcp - √ Connected
plugin:engineering:notion: https://mcp.notion.com/mcp (HTTP) - ! Needs authentication"""


class FakeResult:
    def __init__(self, ok, text):
        self.ok, self.text, self.model_key = ok, text, "claude-sonnet"


class FakeRouter:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def run(self, task_type, prompt, model=None, only_tools=None, **kw):
        self.calls.append({"model": model, "only_tools": only_tools, "prompt": prompt})
        return self.reply


def actions_tests(tmp):
    from engine import actions, settings
    actions.LOG_PATH = tmp / "actions.jsonl"
    actions.STORE_PATH = tmp / "actions.json"
    settings.SETTINGS_PATH = tmp / "settings.json"
    connectors.set_grant("Gmail", "researcher", True)
    connectors.set_grant("Google Calendar", "researcher", True)
    data = connectors._load()
    data["seen"].append({"name": "Google Calendar", "status": "connected"})
    connectors._write(data)

    raw = [
        {"connector": "Gmail", "tool": "send_message", "summary": "מייל ליוסי",
         "details": {"to": "yossi@example.com", "subject": "Hi", "body": "שלום"}},
        {"connector": "Gmail", "tool": "forward", "summary": "x", "details": {"to": "a@b.c"}},
        {"connector": "Gmail", "tool": "trash_thread", "summary": "x", "details": {"thread": "1"}},
        {"connector": "Supabase", "tool": "execute_sql", "summary": "x", "details": {"sql": "drop table x"}},
        {"connector": "Google Calendar", "tool": "create_event", "summary": "x", "details": {}},
        "not a dict",
    ]
    cleaned = actions.clean("researcher", raw)
    check("only allowed, well-formed proposals are kept", [(a["connector"], a["tool"]) for a in cleaned]
          == [("Gmail", "send_message")], str(cleaned))
    check("an agent without the connector cannot propose", actions.clean("critic", raw[:1]) == [])
    many = actions.clean("researcher", raw[:1] * 5)
    check("at most 3 proposals per reply", len(many) == 3)

    stored = actions.propose("researcher", cleaned, "general", "researcher")
    action_id = stored[0]["id"]
    check("a proposal starts pending with a Hebrew label",
          stored[0]["status"] == "pending" and stored[0]["label"] == "שליחת מייל")

    router = FakeRouter(FakeResult(True, "DONE: Email sent, id 18c2 (https://mail.google.com/mail/#all/18c2)"))
    actions.start(action_id)
    try:
        actions.start(action_id)
        check("approving twice is refused", False)
    except actions.ActionError:
        check("approving twice is refused", True)
    done = actions.execute(router, action_id)
    check("a DONE reply shows a friendly line", done["status"] == "done"
          and done["result"] == "המייל נשלח בהצלחה ל-yossi@example.com", str(done))
    check("the card gets the Gmail link", done["link"] == "https://mail.google.com/mail/#all/18c2")
    call = router.calls[-1]
    check("the action runs on Claude with only its tools", call["model"] == "claude-sonnet"
          and call["only_tools"] == connectors.allowed_for_action("Gmail", "send_message"))
    check("the run gets the exact approved text", "yossi@example.com" in call["prompt"] and "שלום" in call["prompt"])

    second = actions.propose("researcher", cleaned, "general", "researcher")[0]["id"]
    actions.start(second)
    check("a FAILED reply marks it failed",
          actions.execute(FakeRouter(FakeResult(True, "FAILED: שני מיילים תואמים")), second)["status"] == "failed")
    third = actions.propose("researcher", cleaned, "general", "researcher")[0]["id"]
    actions.start(third)
    check("an unclear reply is reported as unclear, not done",
          actions.execute(FakeRouter(FakeResult(True, "I think it worked")), third)["status"] == "unknown")
    fourth = actions.propose("researcher", cleaned, "general", "researcher")[0]["id"]
    actions.start(fourth)
    check("Claude not answering marks it failed",
          actions.execute(FakeRouter(FakeResult(False, "")), fourth)["status"] == "failed")

    fifth = actions.propose("researcher", cleaned, "general", "researcher")[0]["id"]
    check("cancel works", actions.cancel(fifth)["status"] == "cancelled")
    try:
        actions.start(fifth)
        check("a cancelled action cannot be approved", False)
    except actions.ActionError:
        check("a cancelled action cannot be approved", True)

    sixth = actions.propose("researcher", cleaned, "general", "researcher")[0]["id"]
    store = actions._load()
    store[sixth]["created"] = "2020-01-01T00:00:00"
    actions._save(store)
    check("an old proposal shows as expired", actions.get(sixth)["status"] == "expired")
    try:
        actions.start(sixth)
        check("an expired proposal cannot run", False)
    except actions.ActionError:
        check("an expired proposal cannot run", True)

    kinds = [e["kind"] for e in actions.recent()]
    check("the log has proposals, approvals, results and cancels",
          {"proposed", "approved", "done", "failed", "unknown", "cancelled"} <= set(kinds), str(kinds))
    note = connectors.prompt_note("researcher")
    check("the agent is told how to propose", "Proposing an action" in note and "send_message" in note
          and "forward" not in note.split("Possible actions")[1].split("Deleting")[0])


def command_line_tests(tmp):
    import json as _json
    from engine import providers
    providers.RULES_DIR = tmp / "rules"
    seen = {}
    real_find, real_run = providers._find, providers._run
    providers._find = lambda name: "claude.cmd"

    def fake_run(args, prompt, cwd, timeout):
        seen["args"] = args
        return 0, '{"result": "ok", "is_error": false}', "", 0.1
    providers._run = fake_run
    try:
        everything = [connectors.tool_name(n, t) for n in ("Vercel", "Gmail", "Supabase") for t in connectors.KNOWN[n]["read"]]
        denied = connectors.denied_except(everything)
        check("the full deny list is longer than cmd.exe allows", len(denied) > 8000, str(len(denied)))
        providers.run_claude("m", "p", ".", tools=",".join(everything), disallowed=denied)
        args = seen["args"]
        check("the command line stays short", sum(len(a) + 1 for a in args) < 2000, str(sum(len(a) for a in args)))
        rules = _json.loads(Path(args[args.index("--settings") + 1]).read_text(encoding="utf-8"))["permissions"]
        check("the settings file has every allow and deny rule",
              rules["allow"] == everything and rules["deny"] == denied.split(","))
        check("basic blocks stay on the command line too", "Bash,Edit,Write,NotebookEdit" in args)
        providers.run_claude("m", "p", ".")
        check("a normal call is unchanged", "--settings" not in seen["args"] and "--allowedTools" in seen["args"])
    finally:
        providers._find, providers._run = real_find, real_run


def routing_tests():
    from engine.orchestrator import _app_agent
    agents = {"strategist": None, "critic": None, "researcher": None, "builder": None}
    check("an email request goes to the agent with Gmail",
          _app_agent("לעצמי רגיל בשביל בדיקה תכתוב טסט ותשלח מייל", agents) == "researcher")
    check("a calendar question goes to the agent with the calendar",
          _app_agent("מה יש לי ביומן השבוע?", agents) in ("strategist", "researcher"))
    check("an ordinary question stays with the manager", _app_agent("מה זה SaaS?", agents) is None)
    check("no agent with that app: the manager answers", _app_agent("תפתח פלייליסט בספוטיפיי", agents) is None)
    connectors.set_grant("Gmail", "secretary", True)
    check("the secretary is preferred for app tasks", _app_agent("תכין טיוטה למייל", agents | {"secretary": None}) == "secretary")
    connectors.set_grant("Gmail", "secretary", False)


def backup_tests(tmp):
    from datetime import date, timedelta
    from engine import backup
    import zipfile
    root = tmp / "root"
    (root / "memory").mkdir(parents=True)
    (root / "memory" / "profile.md").write_text("ron", encoding="utf-8")
    (root / "config").mkdir()
    (root / "config" / "server.yaml").write_text("password: x", encoding="utf-8")
    (root / "config" / "routing.yaml").write_text("a: 1", encoding="utf-8")
    backup.ROOT = root
    backup.BACKUP_DIR = root / "backups"
    backup.SOURCES = [root / "memory", root / "config"]
    made = backup.run(date(2026, 12, 1))
    names = zipfile.ZipFile(made).namelist()
    check("backup has memory and config", "memory/profile.md" in names and "config/routing.yaml" in names, str(names))
    check("backup never has the password file", "config/server.yaml" not in names)
    check("one backup per day", backup.run(date(2026, 12, 1)) is None)
    for i in range(1, 20):
        backup.run(date(2026, 12, 1) + timedelta(days=i))
    kept = sorted(p.name for p in backup.BACKUP_DIR.glob("*.zip"))
    check("only the newest 14 are kept", len(kept) == 14 and kept[-1] == "memory-2026-12-20.zip", str(kept))


def main():
    tmp = Path(tempfile.mkdtemp())
    memory.MEMORY_DIR = tmp
    connectors.STATE_PATH = tmp / "connectors.json"

    seen = connectors.parse_list(LIST_OUTPUT)
    check("parses claude.ai connectors only", [c["name"] for c in seen] ==
          ["Claude Docs", "Google Calendar", "Slack", "Gmail", "Supabase"], str(seen))
    check("reads status", {c["name"]: c["status"] for c in seen}["Slack"] == "needs_auth")
    check("tool name format", connectors.tool_name("Google Drive", "search_files")
          == "mcp__claude_ai_Google_Drive__search_files")

    data = connectors._load()
    data["seen"] = seen
    connectors._write(data)

    check("nothing granted by default", connectors.tools_for("researcher") == [])
    connectors.set_grant("Gmail", "researcher", True)
    tools = connectors.tools_for("researcher")
    check("granted agent gets Gmail read tools", "mcp__claude_ai_Gmail__search_threads" in tools)
    actions = ("send", "create", "update", "delete", "trash", "forward", "reply", "label_", "unlabel", "mark", "apply")
    check("no sending, drafting or deleting", not any(t.split("__")[-1].startswith(actions) for t in tools), str(tools))
    every_tool = [connectors.tool_name(n, t) for n, k in connectors.KNOWN.items() for t in k["read"]]
    check("no connector in the list has a writing tool",
          not any(t.split("__")[-1].startswith(actions + ("execute", "share", "copy", "move", "deploy", "run")) for t in every_tool))
    check("other agents get nothing", connectors.tools_for("critic") == [])

    connectors.set_grant("Supabase", "researcher", True)
    check("Supabase never runs SQL", not any("execute_sql" in t or "apply_migration" in t
                                             for t in connectors.tools_for("researcher")))

    try:
        connectors.set_grant("Claude Docs", "researcher", True)
        check("unknown connector refused", False)
    except connectors.ConnectorError:
        check("unknown connector refused", True)
    try:
        connectors.set_grant("Gmail", "builder", True)
        check("builder cannot get connectors", False)
    except connectors.ConnectorError:
        check("builder cannot get connectors", True)

    connectors.set_grant("Google Calendar", "strategist", True)
    data = connectors._load()
    data["seen"] = [c for c in data["seen"] if c["name"] != "Google Calendar"]
    connectors._write(data)
    check("a grant does nothing while the app is disconnected", connectors.tools_for("strategist") == [])

    connectors.set_grant("Gmail", "researcher", False)
    check("revoking removes the tools", not any("Gmail" in t for t in connectors.tools_for("researcher")))

    note = connectors.prompt_note("researcher")
    check("the agent is told what it can read and that it cannot act", "Supabase" in note and "cannot send" in note)

    # router: connector tools force a Claude model and are added to the allowed list
    router = Router.__new__(Router)
    router.tasks = {"research": {"model": "gemini-pro", "fallback": "claude-sonnet"}}
    router.models = {"gemini-pro": {"provider": "agy", "id": "g"}, "claude-sonnet": {"provider": "claude", "id": "c"}}
    seen_calls = []
    router.run_chain = lambda chain, prompt, task_type, on_delta=None, tools=None, disallowed=None: \
        seen_calls.append((chain, tools, disallowed))
    router.run("research", "p", extra_tools=["mcp__claude_ai_Gmail__get_thread"])
    chain, tools, denied = seen_calls[-1]
    check("connectors run on Claude only", chain == ["claude-sonnet"], str(chain))
    check("web search stays allowed next to the connector", tools.startswith("WebSearch,WebFetch,")
          and tools.endswith("mcp__claude_ai_Gmail__get_thread"), tools)
    check("reading Gmail denies sending it", "mcp__claude_ai_Gmail__send_message" in denied.split(","))
    check("other connectors are denied whole", "mcp__claude_ai_Supabase" in denied.split(","))
    router.run("research", "p")
    chain, tools, denied = seen_calls[-1]
    check("no connectors: the normal chain", chain == ["gemini-pro", "claude-sonnet"] and tools is None)
    check("no connectors: every connector denied", all(f"mcp__{connectors.server_id(n)}" in denied.split(",")
                                                       for n in connectors.KNOWN))
    only = connectors.allowed_for_action("Gmail", "send_message")
    router.run("write_text", "p", model="claude-sonnet", only_tools=only)
    chain, tools, denied = seen_calls[-1]
    check("an approved action gets exactly its tools, no web", tools.split(",") == only)
    denied = denied.split(",")
    check("an approved send cannot forward, trash or draft",
          all(f"mcp__claude_ai_Gmail__{t}" in denied for t in ("forward", "trash_thread", "create_draft", "reply")))
    check("the approved tool itself is not denied", "mcp__claude_ai_Gmail__send_message" not in denied)

    actions_tests(tmp)
    command_line_tests(tmp)
    routing_tests()
    backup_tests(tmp)

    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed.")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
