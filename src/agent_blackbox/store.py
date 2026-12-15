"""The timeline database: one SQLite file per project, at .blackbox/timeline.db."""

import json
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
    detail      TEXT,
    status      TEXT    NOT NULL DEFAULT 'ok',
    undo_of     INTEGER
);
CREATE TABLE IF NOT EXISTS changes (
    event_id    INTEGER NOT NULL,
    path        TEXT    NOT NULL,
    before      TEXT,
    after       TEXT
);
CREATE INDEX IF NOT EXISTS changes_by_event ON changes(event_id);
CREATE TABLE IF NOT EXISTS prompts (
    session_id  TEXT PRIMARY KEY,
    prompt      TEXT
);
CREATE TABLE IF NOT EXISTS pending (
    tool_use_id TEXT PRIMARY KEY,
    data        TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS file_index (
    path        TEXT PRIMARY KEY,
    mtime_ns    INTEGER,
    size        INTEGER,
    hash        TEXT
);
"""

# Columns added after the first release; old databases get them on connect.
MIGRATIONS = {
    "status": "ALTER TABLE events ADD COLUMN status TEXT NOT NULL DEFAULT 'ok'",
    "undo_of": "ALTER TABLE events ADD COLUMN undo_of INTEGER",
}


def blackbox_dir(project) -> Path:
    return Path(project) / ".blackbox"


def connect(project) -> sqlite3.Connection:
    folder = blackbox_dir(project)
    folder.mkdir(parents=True, exist_ok=True)
    # Claude Code can run several hooks at once, so wait for locks instead of failing.
    db = sqlite3.connect(folder / "timeline.db", timeout=30)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    columns = {row[1] for row in db.execute("PRAGMA table_info(events)")}
    for column, sql in MIGRATIONS.items():
        if column not in columns:
            db.execute(sql)
    db.commit()
    return db


def set_prompt(db, session_id, prompt) -> None:
    db.execute(
        "INSERT INTO prompts(session_id, prompt) VALUES(?, ?) "
        "ON CONFLICT(session_id) DO UPDATE SET prompt = excluded.prompt",
        (session_id, prompt),
    )
    db.commit()


def current_prompt(db, session_id):
    row = db.execute(
        "SELECT prompt FROM prompts WHERE session_id = ?", (session_id,)
    ).fetchone()
    return row[0] if row else None


def add_event(
    db,
    session_id,
    action,
    tool=None,
    path=None,
    detail=None,
    changes=(),
    status="ok",
    undo_of=None,
    prompt=None,
):
    """Add one timeline step and the file changes it made. Returns the step number."""
    cur = db.execute(
        "INSERT INTO events(ts, session_id, prompt, action, tool, path, detail, status, undo_of) "
        "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            time.time(),
            session_id,
            prompt if prompt is not None else current_prompt(db, session_id),
            action,
            tool,
            path,
            detail,
            status,
            undo_of,
        ),
    )
    event_id = cur.lastrowid
    db.executemany(
        "INSERT INTO changes(event_id, path, before, after) VALUES(?, ?, ?, ?)",
        [(event_id, p, b, a) for p, b, a in changes],
    )
    db.commit()
    return event_id


def get_event(db, event_id):
    row = db.execute(
        "SELECT id, ts, action, tool, path, detail, prompt, status, undo_of "
        "FROM events WHERE id = ?",
        (event_id,),
    ).fetchone()
    if not row:
        return None
    keys = ("id", "ts", "action", "tool", "path", "detail", "prompt", "status", "undo_of")
    return dict(zip(keys, row))


def events(db):
    return [
        get_event(db, row[0])
        for row in db.execute("SELECT id FROM events ORDER BY id").fetchall()
    ]


def get_changes(db, event_id):
    return db.execute(
        "SELECT path, before, after FROM changes WHERE event_id = ? ORDER BY rowid",
        (event_id,),
    ).fetchall()


def set_status(db, event_id, status) -> None:
    db.execute("UPDATE events SET status = ? WHERE id = ?", (status, event_id))
    db.commit()


def put_pending(db, tool_use_id, data) -> None:
    db.execute(
        "INSERT OR REPLACE INTO pending(tool_use_id, data) VALUES(?, ?)",
        (tool_use_id, json.dumps(data)),
    )
    db.commit()


def pop_pending(db, tool_use_id):
    row = db.execute(
        "SELECT data FROM pending WHERE tool_use_id = ?", (tool_use_id,)
    ).fetchone()
    if not row:
        return None
    db.execute("DELETE FROM pending WHERE tool_use_id = ?", (tool_use_id,))
    db.commit()
    return json.loads(row[0])
