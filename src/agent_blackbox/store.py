"""The timeline: one SQLite file per project, at .blackbox/timeline.db."""

import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          REAL    NOT NULL,
    session_id  TEXT,
    prompt      TEXT,
    action      TEXT    NOT NULL,
    tool        TEXT,
    path        TEXT,
    detail      TEXT
);
CREATE TABLE IF NOT EXISTS prompts (
    session_id  TEXT PRIMARY KEY,
    prompt      TEXT
);
"""


def blackbox_dir(project: Path) -> Path:
    return Path(project) / ".blackbox"


def connect(project: Path) -> sqlite3.Connection:
    folder = blackbox_dir(project)
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "timeline.db")
    db.executescript(SCHEMA)
    return db


def set_prompt(db, session_id: str, prompt: str) -> None:
    db.execute(
        "INSERT INTO prompts(session_id, prompt) VALUES(?, ?) "
        "ON CONFLICT(session_id) DO UPDATE SET prompt = excluded.prompt",
        (session_id, prompt),
    )
    db.commit()


def current_prompt(db, session_id: str):
    row = db.execute(
        "SELECT prompt FROM prompts WHERE session_id = ?", (session_id,)
    ).fetchone()
    return row[0] if row else None


def add_event(db, session_id, action, tool=None, path=None, detail=None, ts=None):
    cur = db.execute(
        "INSERT INTO events(ts, session_id, prompt, action, tool, path, detail) "
        "VALUES(?, ?, ?, ?, ?, ?, ?)",
        (
            ts or time.time(),
            session_id,
            current_prompt(db, session_id),
            action,
            tool,
            path,
            detail,
        ),
    )
    db.commit()
    return cur.lastrowid


def events(db):
    return db.execute(
        "SELECT id, ts, action, tool, path, detail, prompt FROM events ORDER BY id"
    ).fetchall()
