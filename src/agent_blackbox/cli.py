"""Agent Blackbox: see every file your AI agent touched, and undo any step.

  blackbox init           start recording in this project
  blackbox log            show the timeline
  blackbox show N         show what step N changed
  blackbox undo N         undo step N
  blackbox rewind N       undo everything after step N
  blackbox allow PATTERN  let the agent touch a file the guard blocks
  blackbox block PATTERN  add your own secret-file pattern
  blackbox status         is recording on, and how much is stored
  blackbox off            stop recording (your timeline is kept)
"""

import argparse
import difflib
import json
import shlex
import sys
import time
from pathlib import Path

from agent_blackbox import guard, hook, snapshots, store, undo

HOOK_EVENTS = ("UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure")
MARK = "agent_blackbox hook"


def hook_command() -> str:
    return f"{shlex.quote(sys.executable)} -m agent_blackbox hook"


def settings_path(project: Path) -> Path:
    return project / ".claude" / "settings.local.json"


def _ours(group) -> bool:
    return any(MARK in h.get("command", "") for h in group.get("hooks", []))


def init(project: Path) -> Path:
    """Add our hooks to .claude/settings.local.json, keeping anything already there."""
    path = settings_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    settings = json.loads(path.read_text()) if path.exists() else {}
    hooks = settings.setdefault("hooks", {})
    for event in HOOK_EVENTS:
        groups = [g for g in hooks.get(event, []) if not _ours(g)]
        groups.append(
            {"matcher": "*", "hooks": [{"type": "command", "command": hook_command()}]}
        )
        hooks[event] = groups
    path.write_text(json.dumps(settings, indent=2) + "\n")
    store.connect(project).close()
    (store.blackbox_dir(project) / ".gitignore").write_text("*\n")
    return path


def off(project: Path) -> bool:
    path = settings_path(project)
    if not path.exists():
        return False
    settings = json.loads(path.read_text())
    hooks = settings.get("hooks", {})
    removed = False
    for event in list(hooks):
        kept = [g for g in hooks[event] if not _ours(g)]
        removed |= len(kept) != len(hooks[event])
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]
    if not hooks:
        settings.pop("hooks", None)
    path.write_text(json.dumps(settings, indent=2) + "\n")
    return removed


def is_on(project: Path) -> bool:
    path = settings_path(project)
    if not path.exists():
        return False
    hooks = json.loads(path.read_text()).get("hooks", {})
    return any(_ours(g) for groups in hooks.values() for g in groups)


def short(path, project: Path) -> str:
    """Show paths inside the project relative to it: /home/me/proj/app.py -> app.py"""
    if not path:
        return ""
    try:
        return str(Path(path).resolve().relative_to(project.resolve()))
    except ValueError:
        return path


def change_word(before, after) -> str:
    return "created" if before is None else ("deleted" if after is None else "changed")


def show_log(db, project: Path, last=None) -> None:
    rows = store.events(db)
    if last:
        rows = rows[-last:]
    if not rows:
        print("No steps recorded yet. Run your agent in this folder.")
        return
    previous = object()
    for e in rows:
        if e["prompt"] != previous:
            print(f'\nprompt: "{(e["prompt"] or "(unknown)")[:70]}"')
            previous = e["prompt"]
        when = time.strftime("%H:%M:%S", time.localtime(e["ts"]))
        target = short(e["path"], project)
        if e["detail"]:
            target = f"{target}  {e['detail']}".strip()
        tag = {"undone": "  (undone)", "failed": "  (failed)"}.get(e["status"], "")
        print(f"  {e['id']:>4}  {when}  {e['action']:<7} {target[:80]}{tag}")
        changes = store.get_changes(db, e["id"])
        if e["action"] in ("RUN", "UNDO") or len(changes) > 1:
            for path, before, after in changes:
                print(f"{'':20}{change_word(before, after):<8} {short(path, project)}")


def _text(objects, state):
    if state is None:
        return []
    if state == snapshots.TOO_BIG:
        return None
    data = objects.get(state)
    try:
        return data.decode("utf-8").splitlines(keepends=True)
    except UnicodeDecodeError:
        return None


def show_step(db, objects, project: Path, event_id: int) -> int:
    e = store.get_event(db, event_id)
    if not e:
        print(f"There is no step {event_id}.")
        return 1
    print(f"step {e['id']}: {e['action']} {short(e['path'], project)} {e['detail'] or ''}".rstrip())
    print(f'prompt: "{e["prompt"] or "(unknown)"}"   status: {e["status"]}')
    changes = store.get_changes(db, event_id)
    if not changes:
        print("No files changed in this step.")
        return 0
    for path, before, after in changes:
        name = short(path, project)
        print(f"\n{change_word(before, after)}: {name}")
        old, new = _text(objects, before), _text(objects, after)
        if old is None or new is None:
            print("  (binary or very large file, no text diff)")
            continue
        sys.stdout.writelines(
            difflib.unified_diff(old, new, f"a/{name}", f"b/{name}")
        )
    return 0


def folder_size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="blackbox", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="command")
    sub.add_parser("init", help="start recording in this project")
    sub.add_parser("off", help="stop recording (your timeline is kept)")
    sub.add_parser("status", help="is recording on, and how much is stored")
    p = sub.add_parser("log", help="show the timeline")
    p.add_argument("-n", type=int, help="only the last N steps")
    p = sub.add_parser("show", help="show what step N changed")
    p.add_argument("step", type=int)
    for name, text in (("undo", "undo step N"), ("rewind", "undo everything after step N")):
        p = sub.add_parser(name, help=text)
        p.add_argument("step", type=int)
        p.add_argument("--force", action="store_true", help="even if files changed again since")
    for name, text in (("allow", "let the agent touch files matching PATTERN"),
                       ("block", "block files matching PATTERN")):
        p = sub.add_parser(name, help=text)
        p.add_argument("pattern")
    sub.add_parser("hook", help="(used by Claude Code) record one event from stdin")
    args = parser.parse_args(argv)

    if args.cmd == "hook":
        return hook.main()
    here = Path.cwd()
    if args.cmd == "init":
        print(f"Recording on. Hooks added to {short(init(here), here)}")
        print("Start your agent in this folder, then run `blackbox log`.")
        return 0
    if args.cmd == "off":
        print("Recording off. Your timeline is kept." if off(here) else "Recording was not on here.")
        return 0
    if args.cmd in ("allow", "block"):
        guard.add_rule(here, args.cmd, args.pattern)
        print(f"Guard: {args.cmd} {args.pattern}")
        return 0
    if not store.blackbox_dir(here).exists():
        print("Nothing recorded in this folder. Run `blackbox init` first.")
        return 1
    db = store.connect(here)
    objects = snapshots.Objects(here)
    if args.cmd == "status":
        count = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        size = folder_size(store.blackbox_dir(here)) / 1024 / 1024
        print(f"recording: {'on' if is_on(here) else 'off'}   steps: {count}   stored: {size:.1f} MB")
        return 0
    if args.cmd == "log":
        show_log(db, here, args.n)
        return 0
    if args.cmd == "show":
        return show_step(db, objects, here, args.step)
    try:
        if args.cmd == "undo":
            new = undo.undo(db, objects, args.step, force=args.force)
            print(f"Undid step {args.step}. (This undo is step {new}; undo it to redo.)")
        elif args.cmd == "rewind":
            done = undo.rewind(db, objects, args.step, force=args.force)
            where = "the start" if args.step == 0 else f"how things were after step {args.step}"
            print(f"Rewound {len(done)} step(s), back to {where}."
                  if done else f"Nothing to rewind after step {args.step}.")
        return 0
    except undo.UndoError as err:
        print(f"Can't do that: {err}")
        return 1
