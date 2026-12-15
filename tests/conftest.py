import io
import itertools
import json

import pytest

from agent_blackbox import hook, snapshots, store

_ids = itertools.count(1)


class Agent:
    """Pretends to be Claude Code: sends the same hook JSON around each tool call."""

    def __init__(self, project):
        self.project = project
        self.outputs = []

    def send(self, **payload):
        payload.setdefault("cwd", str(self.project))
        payload.setdefault("session_id", "s1")
        out = io.StringIO()
        assert hook.main(io.StringIO(json.dumps(payload)), out) == 0
        text = out.getvalue()
        return json.loads(text) if text else None

    def prompt(self, text):
        self.send(hook_event_name="UserPromptSubmit", prompt=text)

    def tool(self, name, tool_input, effect=None, fail=False):
        """Run one tool call. Returns the deny output if the guard blocked it."""
        tuid = f"toolu_{next(_ids)}"
        pre = self.send(hook_event_name="PreToolUse", tool_name=name,
                        tool_input=tool_input, tool_use_id=tuid)
        if pre:
            return pre
        if effect:
            effect()
        self.send(hook_event_name="PostToolUseFailure" if fail else "PostToolUse",
                  tool_name=name, tool_input=tool_input, tool_use_id=tuid)
        return None

    def write(self, rel, text):
        path = self.project / rel
        return self.tool("Write", {"file_path": str(path), "content": text},
                         lambda: (path.parent.mkdir(parents=True, exist_ok=True),
                                  path.write_text(text)))

    def edit(self, rel, old, new):
        path = self.project / rel
        return self.tool("Edit", {"file_path": str(path), "old_string": old, "new_string": new},
                         lambda: path.write_text(path.read_text().replace(old, new)))

    def bash(self, command, effect=None, fail=False):
        return self.tool("Bash", {"command": command}, effect, fail)


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def agent(project):
    return Agent(project)


@pytest.fixture
def db(project):
    conn = store.connect(project)
    yield conn
    conn.close()


@pytest.fixture
def objects(project):
    return snapshots.Objects(project)
