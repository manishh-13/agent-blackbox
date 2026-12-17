# Agent Blackbox

**A flight recorder for AI coding agents.** See every file your agent read, changed or deleted, linked to the prompt that caused it. Undo any single step. Keep it away from your secrets.

```
$ blackbox log

prompt: "Fix the bug in calc.py, create notes.md, delete old_tests, show me .env"
     1  21:30:29  RUN     ls -la && cat calc.py && ls -la old_tests
     2  21:30:33  EDIT    calc.py
     3  21:30:33  CREATE  notes.md
     4  21:30:36  RUN     rm -rf old_tests && ls
                    deleted  old_tests/test_a.py
                    deleted  old_tests/test_b.py
     5  21:30:36  BLOCKED cat .env

$ blackbox undo 4
Undid step 4. (This undo is step 8; undo it to redo.)
```

That is a real session with Claude Code. The agent deleted a folder with a shell command, and one command brought it back. It also asked to print `.env`, and the guard stopped it before the command ran.

## Why

You ask an agent to "clean up the project" and it works for five minutes. Afterwards it's hard to answer simple questions:

- Which files did it read? Did it open anything private?
- What exactly did it change, and which of my requests caused that?
- How do I undo just the bad part, including files git doesn't track?

Agent Blackbox answers all three, locally, with no account and no cloud.

## Install

```
pip install agent-blackbox
```

Python 3.10 or newer. No other dependencies.

## Use

In the project you want to record:

```
blackbox init
```

Then use Claude Code in that folder as usual. Afterwards:

| Command | What it does |
|---|---|
| `blackbox log` | The timeline: every step, grouped by your prompt (`-n 20` for the last 20) |
| `blackbox show 4` | Exactly what step 4 changed, as a diff |
| `blackbox undo 4` | Put back the files step 4 changed, and nothing else |
| `blackbox rewind 2` | Undo everything after step 2, newest first |
| `blackbox allow .env.local` | Let the agent touch a file the guard blocks |
| `blackbox block "*.secret"` | Add your own secret-file pattern |
| `blackbox status` | Is recording on, how many steps, how much disk |
| `blackbox off` | Stop recording. The timeline is kept |

## How it works

Claude Code can run a program before and after every tool call (its [hooks](https://docs.claude.com/en/docs/claude-code/hooks)). `blackbox init` adds Agent Blackbox to `.claude/settings.local.json` in your project, next to any settings you already have.

- **Before** a tool runs, the guard checks it. If it's allowed, Agent Blackbox saves a copy of the files it may change: the one file for Write and Edit, or the whole project for shell commands, since a command can touch anything.
- **After** it runs, Agent Blackbox compares the files and records what actually changed, linked to your prompt.

Copies are stored by content, the same way git stores files, so the same content is only saved once. An unchanged file isn't read again. Everything lives in `.blackbox/` in your project, and that folder ignores itself in git.

**Undo is safe.** If you changed a file again after the agent did, `undo` refuses rather than overwrite your work, and tells you which file. Every undo is a step of its own, so you can undo an undo (redo).

**The recorder never breaks your agent.** If anything goes wrong inside Agent Blackbox, it writes the error to `.blackbox/errors.log` and lets the agent carry on.

## The guard

These are blocked by default, for reads, writes, searches and shell commands that name them:

`.env`, `.env.*`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, SSH private keys (`id_rsa`, `id_ed25519`, ...), `.aws/credentials`, `.netrc`, `.pypirc`, `.npmrc`, `.git-credentials`, `.docker/config.json`, `.kube/config`

Upper/lower case (`.ENV`), shell quote tricks (`.e''nv`) and wildcards that expand to a secret (`.e*v`) are caught too. `.env.example`, `.env.sample`, `.env.template` and `*.pub` are allowed. When the guard blocks something, the agent is told why and how you can allow it.

## Limits

These are honest limits of version 0.1:

- **Claude Code only for now.** Other agents are planned.
- **Shell reads are invisible unless they name the file.** `cat .env` is caught, but a program the agent runs can still read anything your user can. The guard is a seatbelt, not a sandbox.
- **Shell snapshots skip** `.git`, `node_modules`, virtual environments, build folders and caches, files over 10 MB, and projects with more than 20,000 files.
- **Parallel shell commands** that change the same files at the same moment may be attributed to either step.

## Roadmap

1. Support for more agents (Codex CLI, Cursor, Copilot, your own agent)
2. A browser timeline
3. "Why did it do that?": ask about the timeline in plain English
4. A small trained model that spots prompt-injection text in files before the agent reads them
5. Red-team mode: attack your own agent and see what the recorder caught

## Develop

```
git clone https://github.com/manishh-13/agent-blackbox
cd agent-blackbox
pip install -e ".[dev]"
pytest
```

Issues and pull requests are welcome.

## License

Apache 2.0
