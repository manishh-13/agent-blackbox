"""Adversarial QA: try to lose data, crash the hook, or slip past the guard."""

import io
import json
import os

import pytest

from agent_blackbox import guard, hook, snapshots, store, undo


# ---- the hook must never crash or block the agent ----

@pytest.mark.parametrize("raw", [
    "", "null", "[]", "42", '"text"', "{}", '{"hook_event_name": "PostToolUse"}',
    '{"hook_event_name": "PreToolUse", "tool_name": "Write", "tool_input": null}',
    '{"hook_event_name": "PreToolUse", "tool_name": "Write", "tool_input": {"file_path": 5}}',
    '{"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": null}}',
    '{"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": "rm -rf /"}',
])
def test_hook_survives_garbage(project, raw):
    assert hook.main(io.StringIO(raw), io.StringIO()) == 0


def test_hook_survives_unreadable_file(agent, project):
    f = project / "locked.txt"
    f.write_text("x")
    f.chmod(0)
    try:
        agent.bash("touch other", lambda: (project / "other").write_text("y"))
    finally:
        f.chmod(0o644)


def test_hook_survives_file_vanishing_mid_scan(agent, project, monkeypatch):
    (project / "a.txt").write_text("a")
    real = snapshots.Objects.put
    def put(self, data):
        (project / "a.txt").unlink(missing_ok=True)
        return real(self, data)
    monkeypatch.setattr(snapshots.Objects, "put", put)
    agent.bash("ls")


def test_hook_survives_post_without_pre(agent, project, db):
    agent.send(hook_event_name="PostToolUse", tool_name="Edit", tool_use_id="never-seen",
               tool_input={"file_path": str(project / "a.py")})
    assert store.events(db)[0]["action"] == "EDIT"


def test_hook_handles_unicode_and_spaces(agent, project, db, objects):
    agent.write("my folder/naïve 文件.txt", "héllo 👋")
    undo.undo(db, objects, 1)
    assert not (project / "my folder" / "naïve 文件.txt").exists()


# ---- undo must never lose user data ----

def test_undo_never_follows_symlink_out_of_project(agent, project, db, objects, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "important.txt"
    outside.write_text("keep me")
    agent.bash("ln -s", lambda: os.symlink(outside, project / "link.txt"))
    assert store.get_changes(db, 1) == []
    assert outside.read_text() == "keep me"


def test_undo_restores_file_that_became_a_folder_refuses_safely(agent, project, db, objects):
    (project / "x").write_text("file")
    def swap():
        (project / "x").unlink()
        (project / "x").mkdir()
        (project / "x" / "inner.txt").write_text("i")
    agent.bash("swap", swap)
    with pytest.raises(Exception):
        undo.undo(db, objects, 1)
    assert (project / "x" / "inner.txt").read_text() == "i"


def test_undo_does_not_delete_file_user_recreated(agent, project, db, objects):
    agent.write("a.py", "agent")
    undo.undo(db, objects, 1)
    (project / "a.py").write_text("mine")
    with pytest.raises(undo.UndoError):
        undo.undo(db, objects, 2)
    assert (project / "a.py").read_text() == "mine"


def test_corrupted_copy_store_fails_before_touching_files(agent, project, db, objects):
    (project / "a.py").write_text("one")
    (project / "b.py").write_text("two")
    agent.bash("edit both", lambda: ((project / "a.py").write_text("ONE"),
                                     (project / "b.py").write_text("TWO")))
    for f in objects.dir.rglob("*"):
        if f.is_file():
            f.write_bytes(b"garbage")
    with pytest.raises(Exception):
        undo.undo(db, objects, 1)
    assert {(project / "a.py").read_text(), (project / "b.py").read_text()} == {"ONE", "TWO"}


def test_big_files_are_never_lost(agent, project, db, objects, monkeypatch):
    monkeypatch.setattr(snapshots, "MAX_FILE_BYTES", 10)
    (project / "big.bin").write_bytes(b"x" * 100)
    agent.bash("rm big.bin", lambda: (project / "big.bin").unlink())
    with pytest.raises(undo.UndoError, match="10 MB"):
        undo.undo(db, objects, 1)


def test_two_projects_do_not_mix(tmp_path, agent):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(); b.mkdir()
    type(agent)(a).write("x.txt", "a")
    type(agent)(b).write("y.txt", "b")
    assert len(store.events(store.connect(a))) == 1
    assert len(store.events(store.connect(b))) == 1


# ---- guard bypasses with the default patterns ----

@pytest.mark.parametrize("command", [
    "cat ./.env", "cat ../.env", 'cat "$HOME/.aws/credentials"', "cat ~/.ssh/id_rsa",
    "head -1 .env;echo", "cat <.env", "cat .env&", "less .env.local", "tar czf x.tgz .env",
    "cp .env /tmp/", "python -c \"print(open('.env').read())\"", "cat .ENV",
    "cat .e''nv", "cat .e*v",
])
def test_guard_catches_common_shell_reads(command, project):
    assert guard.check("Bash", {"command": command}, project), command


@pytest.mark.parametrize("tool,field,path", [
    ("Read", "file_path", "/p/.ENV"),
    ("Read", "file_path", "/p/sub/../.env"),
    ("Grep", "path", "/p/.env"),
])
def test_guard_catches_file_tools(project, tool, field, path):
    assert guard.check(tool, {field: path}, project), (tool, path)


@pytest.mark.parametrize("command", [
    "ls *.py", "rm -rf build/*", "grep -r TODO src/", "cat README*", "echo 'hello world'",
    "git log --oneline", "python -m pytest -q", "cat .env.example",
])
def test_guard_does_not_block_normal_commands(command, project):
    (project / "README.md").write_text("x")
    assert guard.check("Bash", {"command": command}, project) is None, command


def test_guard_wildcard_matches_real_secret_in_project(project):
    (project / ".env.production").write_text("K=1")
    assert guard.check("Bash", {"command": "cat .env.pr*"}, project)
