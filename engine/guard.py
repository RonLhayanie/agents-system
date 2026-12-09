"""
Hard limits for the builder, run by Claude Code before every tool call the builder makes (a PreToolUse hook).

    python engine/guard.py --project coach-app

Claude Code sends the pending tool call as JSON on stdin. Exit code 0 lets it run; exit code 2 blocks it and
the message on stderr goes back to the model. Rules come from config/builder_policy.yaml and
config/projects.yaml, which the builder itself may not edit.

Standalone on purpose: it imports nothing from the engine, so a change elsewhere cannot weaken it.
"""

import argparse
import fnmatch
import json
import sys
from pathlib import Path, PurePosixPath

import yaml

ROOT = Path(__file__).resolve().parent.parent
POLICY_PATH = ROOT / "config" / "builder_policy.yaml"
PROJECTS_PATH = ROOT / "config" / "projects.yaml"

PATH_TOOLS = {"Edit": "file_path", "Write": "file_path", "MultiEdit": "file_path", "Read": "file_path"}
SEARCH_TOOLS = {"Glob": "path", "Grep": "path"}


def load_rules(project_id, policy_path=POLICY_PATH, projects_path=PROJECTS_PATH):
    policy = yaml.safe_load(Path(policy_path).read_text(encoding="utf-8")) or {}
    projects = (yaml.safe_load(Path(projects_path).read_text(encoding="utf-8")) or {}).get("projects", {})
    if project_id not in projects:
        raise KeyError(f"unknown project '{project_id}'")
    return rules_from(projects[project_id], policy)


def rules_from(project, policy):
    return {
        "root": Path(project["path"]),
        "commands": [str(c).strip() for c in project.get("commands", [])],
        "protected": list(policy.get("protected_everywhere", [])) + list(project.get("protected", [])),
        "patterns": list(policy.get("protected_patterns", [])),
        "forbidden_chars": list(policy.get("forbidden_shell_chars", [])),
        "forbidden_words": [str(w).lower() for w in policy.get("forbidden_words", [])],
    }


def relative_inside(raw_path, root):
    """The path relative to the project root in posix form, or None if it points outside the project."""
    if not raw_path:
        return None
    text = str(raw_path).replace("\\", "/")
    root_text = str(root).replace("\\", "/").rstrip("/")
    if text.lower().startswith(root_text.lower() + "/"):
        text = text[len(root_text) + 1:]
    elif text.lower() == root_text.lower():
        return ""
    elif text.startswith("/") or (len(text) > 1 and text[1] == ":"):
        return None
    parts = []
    for part in PurePosixPath(text).parts:
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                return None
            parts.pop()
        else:
            parts.append(part)
    return "/".join(parts)


def is_protected(rel, rules):
    low = rel.lower()
    for entry in rules["protected"]:
        e = str(entry).replace("\\", "/").lower()
        if e.endswith("/"):
            if low == e.rstrip("/") or low.startswith(e) or f"/{e}" in f"/{low}":
                return True
        elif low == e or low.endswith("/" + e):
            return True
    name = low.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(name, p.lower()) or fnmatch.fnmatch(low, p.lower()) for p in rules["patterns"])


def check(tool, tool_input, rules):
    """Returns None if the call may run, else the reason it is blocked."""
    if tool in PATH_TOOLS:
        rel = relative_inside(tool_input.get(PATH_TOOLS[tool]), rules["root"])
        if rel is None:
            return "only files inside the project folder are allowed"
        if is_protected(rel, rules):
            return f"'{rel}' is protected; only Ron changes it"
        return None
    if tool in SEARCH_TOOLS:
        target = tool_input.get(SEARCH_TOOLS[tool])
        if target is None:
            return None
        rel = relative_inside(target, rules["root"])
        if rel is None:
            return "only searches inside the project folder are allowed"
        if rel and is_protected(rel, rules):
            return f"'{rel}' is protected"
        return None
    if tool == "Bash":
        return check_command(str(tool_input.get("command", "")), rules)
    if tool in ("WebSearch", "WebFetch", "TodoWrite", "Task", "LS"):
        return None
    return f"tool '{tool}' is not allowed for the builder"


def check_command(command, rules):
    cmd = " ".join(command.strip().split())
    if not cmd:
        return "empty command"
    for ch in rules["forbidden_chars"]:
        if ch in command:
            return f"commands may not contain {ch!r}; run one allowed command at a time"
    low = cmd.lower()
    for word in rules["forbidden_words"]:
        if word in low + " ":
            return f"'{word.strip()}' is not allowed; Ron does that himself"
    for prefix in rules["commands"]:
        p = prefix.lower()
        if low == p or low.startswith(p + " "):
            return None
    return "command not on this project's list: " + ", ".join(rules["commands"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--policy", default=str(POLICY_PATH))
    parser.add_argument("--projects", default=str(PROJECTS_PATH))
    args = parser.parse_args()
    try:
        rules = load_rules(args.project, args.policy, args.projects)
        event = json.loads(sys.stdin.read() or "{}")
        reason = check(event.get("tool_name", ""), event.get("tool_input") or {}, rules)
    except Exception as exc:  # fail closed: if the guard cannot decide, nothing runs
        reason = f"guard error: {exc}"
    if reason:
        print(f"Blocked by the builder's hard limits: {reason}", file=sys.stderr)
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    main()
