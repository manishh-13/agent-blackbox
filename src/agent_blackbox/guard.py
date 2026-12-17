"""The guard: stop the agent from touching secret files unless you allow them.

Patterns are matched against the file name and the end of the path, for
example ".env" matches /project/.env and ".aws/credentials" matches
~/.aws/credentials. Add your own in .blackbox/guard.json:

    {"block": ["*.secret"], "allow": [".env.local"]}
"""

import fnmatch
import glob
import os
import json
import re
from pathlib import Path

from agent_blackbox import store

DEFAULT_BLOCK = [
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519",
    ".aws/credentials", ".netrc", ".pypirc", ".npmrc", ".git-credentials",
    ".docker/config.json", ".kube/config",
]
DEFAULT_ALLOW = [".env.example", ".env.sample", ".env.template", "*.pub"]

FILE_FIELDS = {
    "Read": "file_path", "Write": "file_path", "Edit": "file_path",
    "MultiEdit": "file_path", "NotebookEdit": "notebook_path", "Grep": "path",
}
TOKEN = re.compile(r"[^\s'\"<>|;&()=`,@]+")


def guard_file(project) -> Path:
    return store.blackbox_dir(project) / "guard.json"


def load_rules(project):
    block, allow = list(DEFAULT_BLOCK), list(DEFAULT_ALLOW)
    f = guard_file(project)
    if f.exists():
        extra = json.loads(f.read_text())
        block += extra.get("block", [])
        allow += extra.get("allow", [])
    return block, allow


def add_rule(project, kind, pattern) -> None:
    f = guard_file(project)
    data = json.loads(f.read_text()) if f.exists() else {}
    data.setdefault(kind, [])
    if pattern not in data[kind]:
        data[kind].append(pattern)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(data, indent=2) + "\n")


def _matches(path: str, patterns) -> bool:
    # Case-insensitive: on macOS and Windows, ".ENV" opens the same file as ".env".
    parts = Path(path.replace("\\", "/").lower()).parts
    for pattern in patterns:
        pattern = pattern.lower()
        n = len(Path(pattern).parts)
        tail = "/".join(parts[-n:]) if n <= len(parts) else None
        if tail and fnmatch.fnmatch(tail, pattern):
            return True
    return False


def is_secret(path: str, rules) -> bool:
    block, allow = rules
    return _matches(path, block) and not _matches(path, allow)


def _could_be_secret(glob_token: str, project, rules) -> bool:
    """A shell wildcard like `.e*v` is a secret if it can expand to one.

    First, expand it the way the shell would, against files that exist (like the
    shell, `*` alone skips dotfiles). Second, for wildcards with at least two real
    letters, also check the secret names themselves, in case the file is elsewhere.
    """
    expanded = os.path.expanduser(glob_token)
    try:
        if os.path.isabs(expanded):
            matches = glob.glob(expanded)
        else:
            matches = [os.path.join(project, m) for m in glob.glob(expanded, root_dir=project)]
    except (OSError, ValueError):
        matches = []
    if any(is_secret(m, rules) for m in matches):
        return True
    name = Path(expanded).name.lower()
    if sum(c not in "*?[]" for c in name) < 2:
        return False
    block, _ = rules
    for pattern in block:
        literal = Path(pattern).name.lower()
        if not any(c in literal for c in "*?[") and fnmatch.fnmatch(literal, name):
            return True
    return False


def _shell_tokens(command: str):
    # Drop quotes first, so tricks like .e''nv or ".e"nv become .env again.
    unquoted = command.replace("'", "").replace('"', "").replace("\\", "")
    return TOKEN.findall(unquoted)


def check(tool, tool_input, project):
    """Return a reason string if this tool call should be blocked, else None."""
    rules = load_rules(project)
    if tool in FILE_FIELDS:
        target = (tool_input or {}).get(FILE_FIELDS[tool])
        if target and is_secret(target, rules):
            return f"{Path(target).name} looks like a secret file"
    if tool == "Bash":
        command = (tool_input or {}).get("command") or ""
        for token in _shell_tokens(command):
            if is_secret(token, rules) or (
                any(c in token for c in "*?[") and _could_be_secret(token, project, rules)
            ):
                return f"the command touches {Path(token).name}, which looks like a secret file"
    return None
