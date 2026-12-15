"""Undo one step, or rewind to an earlier step. Every undo is itself a step,
so an undo can be undone too (that is how redo works)."""

from pathlib import Path

from agent_blackbox import snapshots, store


class UndoError(Exception):
    pass


def _short(objects, path) -> str:
    project = objects.dir.parent.parent.resolve()
    try:
        return str(Path(path).resolve().relative_to(project))
    except ValueError:
        return path


def undo(db, objects, event_id, force=False) -> int:
    event = store.get_event(db, event_id)
    if not event:
        raise UndoError(f"there is no step {event_id}")
    if event["status"] == "undone":
        raise UndoError(f"step {event_id} is already undone")
    if event["status"] == "blocked":
        raise UndoError(f"step {event_id} was blocked, so it changed nothing")
    changes = store.get_changes(db, event_id)
    if not changes:
        raise UndoError(f"step {event_id} did not change any files")
    for path, before, _after in changes:
        if before == snapshots.TOO_BIG:
            raise UndoError(f"{path} was larger than 10 MB, so no copy was kept")
    current = {path: snapshots.snapshot_file(objects, path) for path, _, _ in changes}
    conflicts = [path for path, _, after in changes if current[path] != after]
    if conflicts and not force:
        raise UndoError(
            "these files changed again after that step, so undo would lose newer work:\n  "
            + "\n  ".join(_short(objects, c) for c in conflicts)
            + "\nUse --force to undo anyway."
        )
    for path, before, _after in changes:
        snapshots.restore(objects, path, before)
    store.set_status(db, event_id, "undone")
    if event["action"] == "UNDO" and event["undo_of"]:
        store.set_status(db, event["undo_of"], "ok")  # undoing an undo = redo
        label = f"redid step {event['undo_of']}"
    else:
        label = f"undid step {event_id}"
    return store.add_event(
        db, None, "UNDO", None, None, label,
        [(path, current[path], before) for path, before, _ in changes],
        undo_of=event_id, prompt="(you, from the blackbox command line)",
    )


def rewind(db, objects, to_event_id, force=False) -> list:
    """Undo every step after `to_event_id`, newest first, until the files are back
    to how they were right after that step. Returns the new undo step numbers."""
    done = []
    while True:
        candidates = db.execute(
            "SELECT e.id FROM events e WHERE e.id > ? AND e.status = 'ok' "
            "AND EXISTS (SELECT 1 FROM changes c WHERE c.event_id = e.id) "
            "ORDER BY e.id DESC",
            (to_event_id,),
        ).fetchall()
        todo = [row[0] for row in candidates if row[0] not in done]
        if not todo:
            return done
        done.append(undo(db, objects, todo[0], force=force))
