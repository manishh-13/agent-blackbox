"""Hook receiver: Claude Code runs this after every tool call and on every prompt.

Claude Code sends one JSON object on stdin. We turn it into one timeline row.
Golden rule: the recorder must never break the agent, so every error is
swallowed and written to .blackbox/errors.log, and we always exit 0.
"""

import json
import sys
import traceback
from pathlib import Path

from agent_blackbox import store

# Claude Code tool name -> (timeline action, which input field holds the target)
TOOL_ACTIONS = {
    "Read": ("READ", "file_path"),
    "Write": ("WRITE", "file_path"),
    "Edit": ("EDIT", "file_path"),
    "MultiEdit": ("EDIT", "file_path"),
    "NotebookEdit": ("EDIT", "notebook_path"),
    "Glob": ("SEARCH", "pattern"),
    "Grep": ("SEARCH", "pattern"),
    "Bash": ("RUN", "command"),
}


def to_event(payload: dict):
    """Map one hook payload to (action, tool, path, detail), or None to skip."""
    tool = payload.get("tool_name")
    if tool not in TOOL_ACTIONS:
        return None
    action, field = TOOL_ACTIONS[tool]
    tool_input = payload.get("tool_input") or {}
    target = tool_input.get(field)
    if action == "RUN":
        return action, tool, None, target
    if action == "SEARCH":
        return action, tool, tool_input.get("path"), target
    return action, tool, target, None


def handle(payload: dict) -> None:
    project = Path(payload.get("cwd") or ".")
    db = store.connect(project)
    session = payload.get("session_id")
    name = payload.get("hook_event_name")
    if name == "UserPromptSubmit":
        store.set_prompt(db, session, payload.get("prompt", ""))
    elif name == "PostToolUse":
        event = to_event(payload)
        if event:
            store.add_event(db, session, *event)
    db.close()


def main(stdin=None) -> int:
    raw = (stdin or sys.stdin).read()
    try:
        handle(json.loads(raw))
    except Exception:  # never break the agent
        try:
            cwd = json.loads(raw).get("cwd", ".")
        except Exception:
            cwd = "."
        log = store.blackbox_dir(Path(cwd)) / "errors.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as f:
            f.write(traceback.format_exc() + "\n")
    return 0
