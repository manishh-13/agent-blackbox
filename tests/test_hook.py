import io
import json

from agent_blackbox import hook, store


def actions(db):
    return [(e["action"], e["path"], e["status"]) for e in store.events(db)]


def test_records_each_tool_with_the_prompt_that_caused_it(agent, project, db):
    (project / "app.py").write_text("a\n")
    agent.prompt("fix the bug")
    agent.tool("Read", {"file_path": str(project / "app.py")})
    agent.edit("app.py", "a", "b")
    agent.write("new.py", "x")
    rows = store.events(db)
    assert [(e["action"], e["prompt"]) for e in rows] == [
        ("READ", "fix the bug"), ("EDIT", "fix the bug"), ("CREATE", "fix the bug"),
    ]


def test_edit_and_create_save_before_and_after(agent, project, db):
    (project / "app.py").write_text("old\n")
    agent.edit("app.py", "old", "new")
    agent.write("new.py", "x")
    (path, before, after), = store.get_changes(db, 1)
    assert path == str((project / "app.py").resolve()) and before and after and before != after
    (_, before, after), = store.get_changes(db, 2)
    assert before is None and after


def test_shell_command_changes_are_found_by_scanning(agent, project, db):
    (project / "old").mkdir()
    (project / "old" / "a.py").write_text("a")
    (project / "old" / "b.py").write_text("b")
    (project / "keep.py").write_text("k")

    def rm():
        for f in (project / "old").iterdir():
            f.unlink()
        (project / "old").rmdir()
        (project / "made.txt").write_text("m")

    agent.bash("rm -rf old && echo m > made.txt", rm)
    changes = {p.split("/")[-1]: (b is None, a is None) for p, b, a in store.get_changes(db, 1)}
    assert changes == {"a.py": (False, True), "b.py": (False, True), "made.txt": (True, False)}


def test_read_only_commands_record_no_changes(agent, project, db):
    (project / "a.py").write_text("a")
    agent.bash("ls")
    assert store.events(db)[0]["action"] == "RUN"
    assert store.get_changes(db, 1) == []


def test_failed_tool_still_records_what_changed(agent, project, db):
    agent.bash("make", lambda: (project / "half.o").write_text("x"), fail=True)
    e = store.events(db)[0]
    assert e["status"] == "failed"
    assert len(store.get_changes(db, e["id"])) == 1


def test_skips_noise_folders(agent, project, db):
    agent.bash("npm install", lambda: ((project / "node_modules").mkdir(),
                                       (project / "node_modules" / "x.js").write_text("x")))
    assert store.get_changes(db, 1) == []


def test_relative_paths_are_resolved_against_cwd(agent, project, db):
    agent.tool("Write", {"file_path": "rel.txt", "content": "x"},
               lambda: (project / "rel.txt").write_text("x"))
    assert store.events(db)[0]["path"] == str((project / "rel.txt").resolve())


def test_unknown_tools_are_skipped(agent, db):
    agent.tool("WebFetch", {"url": "https://example.com"})
    assert store.events(db) == []


def test_bad_input_never_breaks_the_agent(project):
    assert hook.main(io.StringIO("this is not json"), io.StringIO()) == 0
    assert (project / ".blackbox" / "errors.log").exists()


def test_internal_error_is_logged_not_raised(agent, project, monkeypatch):
    monkeypatch.setattr(store, "add_event", lambda *a, **k: 1 / 0)
    agent.tool("Read", {"file_path": str(project / "x")})
    assert "ZeroDivisionError" in (project / ".blackbox" / "errors.log").read_text()


def test_uses_claude_project_dir_when_agent_changed_folder(agent, project, monkeypatch):
    sub = project / "sub"
    sub.mkdir()
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))
    agent.send(hook_event_name="PostToolUse", tool_name="Read", cwd=str(sub),
               tool_use_id="t1", tool_input={"file_path": "a"})
    assert (project / ".blackbox" / "timeline.db").exists()
    assert not (sub / ".blackbox").exists()


def test_old_session_1_database_is_upgraded(project):
    import sqlite3
    (project / ".blackbox").mkdir()
    old = sqlite3.connect(project / ".blackbox" / "timeline.db")
    old.execute("CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
                "session_id TEXT, prompt TEXT, action TEXT NOT NULL, tool TEXT, path TEXT, detail TEXT)")
    old.execute("INSERT INTO events(ts, action) VALUES(1, 'READ')")
    old.commit()
    old.close()
    db = store.connect(project)
    assert store.events(db)[0]["status"] == "ok"
