"""Hook receiver: Claude Code runs this before and after every tool call.

Claude Code sends one JSON object on stdin. Before a tool runs we check the
guard and save copies of the files it may change; after it runs we record the
step and what actually changed.

Golden rule: the recorder must never break the agent. Every error is written
to .blackbox/errors.log and we always exit 0.
"""

import json
import os
import sys
import traceback
from pathlib import Path

from agent_blackbox import guard, snapshots, store

# Claude Code tool name -> (timeline action, input field holding the target)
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
FILE_WRITERS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}


def project_root(payload) -> Path:
    return Path(os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or ".").resolve()


def absolute(path, payload) -> str:
    p = Path(path)
    if not p.is_absolute():
        p = Path(payload.get("cwd") or ".") / p
    return str(p.resolve())


def to_event(payload):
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
    return action, tool, absolute(target, payload) if target else None, None


def deny(reason):
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": f"Blocked by Agent Blackbox: {reason}. "
            "The user can allow it with `blackbox allow <pattern>`.",
        }
    }


def before_tool(db, objects, payload, root):
    tool = payload.get("tool_name")
    tool_input = payload.get("tool_input") or {}
    reason = guard.check(tool, tool_input, root)
    if reason:
        event = to_event(payload) or ("BLOCKED", tool, None, None)
        _, _, path, detail = event
        store.add_event(
            db, payload.get("session_id"), "BLOCKED", tool, path,
            detail or reason, status="blocked",
        )
        return deny(reason)
    tool_use_id = payload.get("tool_use_id")
    if not tool_use_id:
        return None
    if tool in FILE_WRITERS:
        field = TOOL_ACTIONS[tool][1]
        if tool_input.get(field):
            path = absolute(tool_input[field], payload)
            store.put_pending(
                db, tool_use_id, {"files": {path: snapshots.snapshot_file(objects, path)}}
            )
    elif tool == "Bash":
        try:
            store.put_pending(db, tool_use_id, {"files": snapshots.scan(db, objects, root)})
        except snapshots.TooManyFiles:
            store.put_pending(db, tool_use_id, {"skipped": "too many files to snapshot"})
    return None


def after_tool(db, objects, payload, root, failed=False):
    event = to_event(payload)
    pending = store.pop_pending(db, payload.get("tool_use_id"))
    if not event:
        return
    action, tool, path, detail = event
    changes = []
    if pending and "files" in pending:
        before = pending["files"]
        if tool == "Bash":
            try:
                after = snapshots.scan(db, objects, root)
            except snapshots.TooManyFiles:
                after = before
        else:
            after = {p: snapshots.snapshot_file(objects, p) for p in before}
        changes = snapshots.diff_states(before, after)
    if tool in FILE_WRITERS and changes:
        _, was, now = changes[0]
        action = "CREATE" if was is None else ("DELETE" if now is None else "EDIT")
    if pending and "skipped" in pending:
        detail = f"{detail}  (no undo: {pending['skipped']})"
    store.add_event(
        db, payload.get("session_id"), action, tool, path, detail, changes,
        status="failed" if failed else "ok",
    )


def handle(payload):
    root = project_root(payload)
    db = store.connect(root)
    objects = snapshots.Objects(root)
    try:
        name = payload.get("hook_event_name")
        if name == "UserPromptSubmit":
            store.set_prompt(db, payload.get("session_id"), payload.get("prompt", ""))
        elif name == "PreToolUse":
            return before_tool(db, objects, payload, root)
        elif name == "PostToolUse":
            after_tool(db, objects, payload, root)
        elif name == "PostToolUseFailure":
            after_tool(db, objects, payload, root, failed=True)
        return None
    finally:
        db.close()


def main(stdin=None, stdout=None) -> int:
    raw = (stdin or sys.stdin).read()
    try:
        output = handle(json.loads(raw))
        if output:
            (stdout or sys.stdout).write(json.dumps(output))
    except Exception:  # never break the agent
        try:
            root = project_root(json.loads(raw))
        except Exception:
            root = Path(".")
        log = store.blackbox_dir(root) / "errors.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as f:
            f.write(traceback.format_exc() + "\n")
    return 0
