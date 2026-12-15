import pytest

from agent_blackbox import store, undo


def test_undo_edit_restores_exact_content(agent, project, db, objects):
    f = project / "app.py"
    f.write_text("line1\nold\n")
    agent.edit("app.py", "old", "new")
    undo.undo(db, objects, 1)
    assert f.read_text() == "line1\nold\n"
    assert store.get_event(db, 1)["status"] == "undone"


def test_undo_create_removes_the_file(agent, project, db, objects):
    agent.write("new.py", "x")
    undo.undo(db, objects, 1)
    assert not (project / "new.py").exists()


def test_undo_shell_rm_brings_files_back(agent, project, db, objects):
    (project / "old").mkdir()
    (project / "old" / "a.py").write_text("aaa")
    (project / "old" / "b.bin").write_bytes(b"\x00\xff\x10")

    def rm():
        for f in (project / "old").iterdir():
            f.unlink()

    agent.bash("rm old/*", rm)
    undo.undo(db, objects, 1)
    assert (project / "old" / "a.py").read_text() == "aaa"
    assert (project / "old" / "b.bin").read_bytes() == b"\x00\xff\x10"


def test_undo_only_touches_that_step(agent, project, db, objects):
    (project / "a.py").write_text("a")
    agent.edit("a.py", "a", "A")
    agent.write("b.py", "b")
    undo.undo(db, objects, 1)
    assert (project / "a.py").read_text() == "a"
    assert (project / "b.py").read_text() == "b"


def test_undo_refuses_when_file_changed_again(agent, project, db, objects):
    (project / "a.py").write_text("1")
    agent.edit("a.py", "1", "2")
    (project / "a.py").write_text("3 (my own edit)")
    with pytest.raises(undo.UndoError, match="changed again"):
        undo.undo(db, objects, 1)
    assert (project / "a.py").read_text() == "3 (my own edit)"
    undo.undo(db, objects, 1, force=True)
    assert (project / "a.py").read_text() == "1"


def test_undo_the_undo_is_redo(agent, project, db, objects):
    (project / "a.py").write_text("1")
    agent.edit("a.py", "1", "2")
    u = undo.undo(db, objects, 1)
    assert (project / "a.py").read_text() == "1"
    undo.undo(db, objects, u)
    assert (project / "a.py").read_text() == "2"
    assert store.get_event(db, 1)["status"] == "ok"


@pytest.mark.parametrize("step,message", [(99, "no step"), (1, "did not change")])
def test_undo_errors(agent, project, db, objects, step, message):
    agent.bash("ls")
    with pytest.raises(undo.UndoError, match=message):
        undo.undo(db, objects, step)


def test_cannot_undo_twice(agent, project, db, objects):
    agent.write("a.py", "x")
    undo.undo(db, objects, 1)
    with pytest.raises(undo.UndoError, match="already undone"):
        undo.undo(db, objects, 1)


def test_restores_file_mode(agent, project, db, objects):
    f = project / "run.sh"
    f.write_text("echo 1\n")
    f.chmod(0o755)
    agent.edit("run.sh", "1", "2")
    undo.undo(db, objects, 1)
    assert f.stat().st_mode & 0o777 == 0o755


def state(project):
    return {p.relative_to(project).as_posix(): p.read_text()
            for p in sorted(project.rglob("*"))
            if p.is_file() and ".blackbox" not in p.parts}


def test_rewind_returns_to_an_earlier_step(agent, project, db, objects):
    (project / "a.py").write_text("a0")
    agent.edit("a.py", "a0", "a1")                       # 1
    after_step_1 = state(project)
    agent.write("b.py", "b")                             # 2
    agent.edit("a.py", "a1", "a2")                       # 3
    agent.bash("rm a.py", lambda: (project / "a.py").unlink())  # 4
    undo.undo(db, objects, 2)                            # 5 (an undo inside the range)
    undo.rewind(db, objects, 1)
    assert state(project) == after_step_1


def test_rewind_can_itself_be_undone_step_by_step(agent, project, db, objects):
    agent.write("a.py", "a")
    agent.write("b.py", "b")
    done = undo.rewind(db, objects, 0)
    assert state(project) == {}
    for step in reversed(done):
        undo.undo(db, objects, step)
    assert state(project) == {"a.py": "a", "b.py": "b"}


def test_redo_of_folder_delete_leaves_no_empty_folder(agent, project, db, objects):
    (project / "old").mkdir()
    (project / "old" / "a.py").write_text("a")

    def rm():
        (project / "old" / "a.py").unlink()
        (project / "old").rmdir()

    agent.bash("rm -rf old", rm)
    u = undo.undo(db, objects, 1)
    assert (project / "old" / "a.py").exists()
    undo.undo(db, objects, u)
    assert not (project / "old").exists()
    assert project.exists()


def test_conflict_message_uses_short_paths(agent, project, db, objects):
    (project / "a.py").write_text("1")
    agent.edit("a.py", "1", "2")
    (project / "a.py").write_text("3")
    with pytest.raises(undo.UndoError) as err:
        undo.undo(db, objects, 1)
    assert "\n  a.py\n" in str(err.value)
