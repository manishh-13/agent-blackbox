"""Command line: blackbox init | hook | log"""

import argparse
import json
import shlex
import sys
import time
from pathlib import Path

from agent_blackbox import hook, store

HOOK_EVENTS = ("UserPromptSubmit", "PostToolUse")


def hook_command() -> str:
    return f"{shlex.quote(sys.executable)} -m agent_blackbox hook"


def init(project: Path) -> Path:
    """Add our hooks to .claude/settings.local.json, keeping anything already there."""
    settings_path = project / ".claude" / "settings.local.json"
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings = json.loads(settings_path.read_text()) if settings_path.exists() else {}
    hooks = settings.setdefault("hooks", {})
    ours = {"type": "command", "command": hook_command()}
    for event in HOOK_EVENTS:
        groups = hooks.setdefault(event, [])
        already = any(
            "agent_blackbox hook" in h.get("command", "")
            for g in groups
            for h in g.get("hooks", [])
        )
        if not already:
            groups.append({"matcher": "*", "hooks": [ours]})
    settings_path.write_text(json.dumps(settings, indent=2) + "\n")
    store.connect(project).close()
    gitignore = project / ".blackbox" / ".gitignore"
    gitignore.write_text("*\n")
    return settings_path


def short(path, project: Path) -> str:
    """Show paths inside the project relative to it: /home/me/proj/app.py -> app.py"""
    if not path:
        return ""
    try:
        return str(Path(path).resolve().relative_to(project.resolve()))
    except ValueError:
        return path


def show_log(project: Path) -> None:
    rows = store.events(store.connect(project))
    if not rows:
        print("No events yet.")
        return
    last_prompt = object()
    for id_, ts, action, tool, path, detail, prompt in rows:
        if prompt != last_prompt:
            print(f'\nprompt: "{(prompt or "(unknown)")[:70]}"')
            last_prompt = prompt
        when = time.strftime("%H:%M:%S", time.localtime(ts))
        target = short(path, project)
        if detail:
            target = f"{target}  {detail}".strip()
        print(f"  {id_:>4}  {when}  {action:<7} {target[:90]}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="blackbox", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="start recording in this project")
    sub.add_parser("hook", help="(used by Claude Code) record one event from stdin")
    sub.add_parser("log", help="show the timeline")
    args = parser.parse_args(argv)
    here = Path.cwd()
    if args.cmd == "init":
        path = init(here)
        print(f"Recording on. Hooks added to {path}")
        return 0
    if args.cmd == "hook":
        return hook.main()
    if args.cmd == "log":
        show_log(here)
        return 0
    return 1
