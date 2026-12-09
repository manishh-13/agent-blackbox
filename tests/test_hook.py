import io
import json

from agent_blackbox import cli, hook, store


def send(tmp_path, **payload):
    payload.setdefault("cwd", str(tmp_path))
    payload.setdefault("session_id", "s1")
    return hook.main(io.StringIO(json.dumps(payload)))


def rows(tmp_path):
    return store.events(store.connect(tmp_path))


def test_records_file_tools_with_their_prompt(tmp_path):
    send(tmp_path, hook_event_name="UserPromptSubmit", prompt="fix the bug")
    send(tmp_path, hook_event_name="PostToolUse", tool_name="Read",
         tool_input={"file_path": "/p/app.py"})
    send(tmp_path, hook_event_name="PostToolUse", tool_name="Edit",
         tool_input={"file_path": "/p/app.py", "old_string": "a", "new_string": "b"})
    send(tmp_path, hook_event_name="PostToolUse", tool_name="Write",
         tool_input={"file_path": "/p/new.py", "content": "x"})
    got = [(r[2], r[4], r[6]) for r in rows(tmp_path)]
    assert got == [
        ("READ", "/p/app.py", "fix the bug"),
        ("EDIT", "/p/app.py", "fix the bug"),
        ("WRITE", "/p/new.py", "fix the bug"),
    ]


def test_shell_commands_keep_the_command_text(tmp_path):
    send(tmp_path, hook_event_name="PostToolUse", tool_name="Bash",
         tool_input={"command": "rm -rf old_tests"})
    (_, _, action, tool, path, detail, _), = rows(tmp_path)
    assert (action, tool, path, detail) == ("RUN", "Bash", None, "rm -rf old_tests")


def test_new_prompt_is_linked_to_later_events(tmp_path):
    send(tmp_path, hook_event_name="UserPromptSubmit", prompt="first")
    send(tmp_path, hook_event_name="PostToolUse", tool_name="Read",
         tool_input={"file_path": "a"})
    send(tmp_path, hook_event_name="UserPromptSubmit", prompt="second")
    send(tmp_path, hook_event_name="PostToolUse", tool_name="Read",
         tool_input={"file_path": "b"})
    assert [r[6] for r in rows(tmp_path)] == ["first", "second"]


def test_unknown_tools_are_skipped(tmp_path):
    send(tmp_path, hook_event_name="PostToolUse", tool_name="WebFetch",
         tool_input={"url": "https://example.com"})
    assert rows(tmp_path) == []


def test_bad_input_never_breaks_the_agent(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert hook.main(io.StringIO("this is not json")) == 0
    assert (tmp_path / ".blackbox" / "errors.log").exists()


def test_init_keeps_existing_settings_and_is_idempotent(tmp_path):
    settings = tmp_path / ".claude" / "settings.local.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"permissions": {"allow": ["Read"]}}))
    cli.init(tmp_path)
    cli.init(tmp_path)
    data = json.loads(settings.read_text())
    assert data["permissions"] == {"allow": ["Read"]}
    for event in cli.HOOK_EVENTS:
        assert len(data["hooks"][event]) == 1
    assert (tmp_path / ".blackbox" / ".gitignore").read_text() == "*\n"


def test_log_shows_project_relative_paths(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    send(tmp_path, hook_event_name="PostToolUse", tool_name="Read",
         tool_input={"file_path": str(tmp_path / "src" / "app.py")})
    send(tmp_path, hook_event_name="PostToolUse", tool_name="Read",
         tool_input={"file_path": "/etc/hosts"})
    cli.show_log(tmp_path)
    out = capsys.readouterr().out
    assert "READ    src/app.py" in out
    assert "READ    /etc/hosts" in out
