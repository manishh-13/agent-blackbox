import json

from agent_blackbox import cli, store


def test_init_keeps_existing_settings_and_is_idempotent(project):
    settings = project / ".claude" / "settings.local.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"permissions": {"allow": ["Read"]},
                                    "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "say hi"}]}]}}))
    cli.init(project)
    cli.init(project)
    data = json.loads(settings.read_text())
    assert data["permissions"] == {"allow": ["Read"]}
    assert data["hooks"]["Stop"][0]["hooks"][0]["command"] == "say hi"
    for event in cli.HOOK_EVENTS:
        assert len(data["hooks"][event]) == 1
    assert (project / ".blackbox" / ".gitignore").read_text() == "*\n"


def test_off_removes_only_our_hooks(project):
    settings = project / ".claude" / "settings.local.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "say hi"}]}]}}))
    cli.init(project)
    assert cli.is_on(project)
    assert cli.off(project)
    assert not cli.is_on(project)
    assert json.loads(settings.read_text())["hooks"] == {
        "Stop": [{"hooks": [{"type": "command", "command": "say hi"}]}]}


def test_full_flow_through_the_command_line(agent, project, capsys):
    assert cli.main(["init"]) == 0
    (project / "calc.py").write_text("return a - b\n")
    agent.prompt("fix add")
    agent.edit("calc.py", "-", "+")
    agent.bash("rm calc.py", lambda: (project / "calc.py").unlink())
    (project / ".env").write_text("K=1")
    agent.tool("Read", {"file_path": str(project / ".env")})
    capsys.readouterr()

    assert cli.main(["log"]) == 0
    out = capsys.readouterr().out
    assert 'prompt: "fix add"' in out
    assert "EDIT    calc.py" in out
    assert "deleted  calc.py" in out
    assert "BLOCKED .env" in out

    assert cli.main(["show", "1"]) == 0
    out = capsys.readouterr().out
    assert "-return a - b" in out and "+return a + b" in out

    assert cli.main(["undo", "2"]) == 0
    assert (project / "calc.py").read_text() == "return a + b\n"
    assert cli.main(["rewind", "0"]) == 0
    assert (project / "calc.py").read_text() == "return a - b\n"
    capsys.readouterr()
    assert cli.main(["log", "-n", "2"]) == 0
    assert "UNDO" in capsys.readouterr().out

    assert cli.main(["undo", "3"]) == 1
    assert "blocked" in capsys.readouterr().out
    assert cli.main(["status"]) == 0
    assert "recording: on" in capsys.readouterr().out
    assert cli.main(["show", "99"]) == 1


def test_commands_explain_when_nothing_is_recorded(project, capsys):
    assert cli.main(["log"]) == 1
    assert "blackbox init" in capsys.readouterr().out


def test_show_handles_binary_files(agent, project, capsys):
    cli.main(["init"])
    agent.tool("Write", {"file_path": str(project / "img.bin")},
               lambda: (project / "img.bin").write_bytes(b"\x89PNG\x00\xff"))
    capsys.readouterr()
    cli.main(["show", "1"])
    assert "binary" in capsys.readouterr().out
