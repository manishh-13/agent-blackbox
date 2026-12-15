"""The guard: stop the agent from touching secret files unless you allow them.

Patterns are matched against the file name and the end of the path, for
example ".env" matches /project/.env and ".aws/credentials" matches
~/.aws/credentials. Add your own in .blackbox/guard.json:

    {"block": ["*.secret"], "allow": [".env.local"]}
"""

import fnmatch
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
    parts = Path(path.replace("\\", "/")).parts
    for pattern in patterns:
        n = len(Path(pattern).parts)
        tail = "/".join(parts[-n:]) if n <= len(parts) else None
        if tail and fnmatch.fnmatch(tail, pattern):
            return True
    return False


def is_secret(path: str, rules) -> bool:
    block, allow = rules
    return _matches(path, block) and not _matches(path, allow)


def check(tool, tool_input, project):
    """Return a reason string if this tool call should be blocked, else None."""
    rules = load_rules(project)
    if tool in FILE_FIELDS:
        target = (tool_input or {}).get(FILE_FIELDS[tool])
        if target and is_secret(target, rules):
            return f"{Path(target).name} looks like a secret file"
    if tool == "Bash":
        command = (tool_input or {}).get("command") or ""
        for token in TOKEN.findall(command):
            if is_secret(token, rules):
                return f"the command touches {Path(token).name}, which looks like a secret file"
    return None
