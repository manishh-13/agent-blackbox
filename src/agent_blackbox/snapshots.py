"""File copies, stored by content like git does, so the same content is saved once.

A file's state is its content hash, or None when the file does not exist.
"""

import hashlib
import os
import zlib
from pathlib import Path

from agent_blackbox import store

TOO_BIG = "!too-big"
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_SCAN_FILES = 20_000
SKIP_DIRS = {
    ".git", ".blackbox", ".claude", "node_modules", ".venv", "venv", "__pycache__",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox", ".next", "dist", "build",
    "target", ".gradle", ".idea",
}


class TooManyFiles(Exception):
    pass


class Objects:
    def __init__(self, project):
        self.dir = store.blackbox_dir(project) / "objects"

    def _path(self, digest) -> Path:
        return self.dir / digest[:2] / digest[2:]

    def put(self, data: bytes) -> str:
        digest = hashlib.sha256(data).hexdigest()
        target = self._path(digest)
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
            tmp.write_bytes(zlib.compress(data))
            os.replace(tmp, target)
        return digest

    def get(self, digest) -> bytes:
        return zlib.decompress(self._path(digest).read_bytes())


def snapshot_file(objects: Objects, path) -> str | None:
    """Save the file's current content and return its hash (None if it doesn't exist)."""
    p = Path(path)
    if not p.is_file():
        return None
    if p.stat().st_size > MAX_FILE_BYTES:
        return TOO_BIG
    return objects.put(p.read_bytes())


def scan(db, objects: Objects, project) -> dict:
    """Snapshot every file in the project. Unchanged files are not re-read (mtime cache)."""
    project = Path(project)
    result, seen = {}, 0
    for root, dirs, files in os.walk(project):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            p = Path(root) / name
            if p.is_symlink():
                continue
            seen += 1
            if seen > MAX_SCAN_FILES:
                raise TooManyFiles(f"more than {MAX_SCAN_FILES} files")
            try:
                st = p.stat()
            except OSError:
                continue
            key = str(p)
            row = db.execute(
                "SELECT mtime_ns, size, hash FROM file_index WHERE path = ?", (key,)
            ).fetchone()
            if row and row[0] == st.st_mtime_ns and row[1] == st.st_size:
                result[key] = row[2]
                continue
            digest = TOO_BIG if st.st_size > MAX_FILE_BYTES else objects.put(p.read_bytes())
            db.execute(
                "INSERT OR REPLACE INTO file_index(path, mtime_ns, size, hash) VALUES(?, ?, ?, ?)",
                (key, st.st_mtime_ns, st.st_size, digest),
            )
            result[key] = digest
    db.commit()
    return result


def diff_states(before: dict, after: dict):
    return [
        (p, before.get(p), after.get(p))
        for p in sorted(set(before) | set(after))
        if before.get(p) != after.get(p)
    ]


def _remove_empty_parents(folder: Path, project: Path) -> None:
    """After deleting a file, remove folders it leaves empty, never above the project."""
    project = project.resolve()
    folder = folder.resolve()
    while folder != project and project in folder.parents:
        try:
            folder.rmdir()  # only succeeds when empty
        except OSError:
            return
        folder = folder.parent


def restore(objects: Objects, path, state) -> None:
    """Put a file back to a saved state (None means: the file should not exist)."""
    p = Path(path)
    if state is None:
        if p.is_file() or p.is_symlink():
            p.unlink()
            _remove_empty_parents(p.parent, objects.dir.parent.parent)
        return
    if state == TOO_BIG:
        raise ValueError(f"{path} was larger than 10 MB, so no copy was kept")
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.blackbox.tmp")
    tmp.write_bytes(objects.get(state))
    if p.exists():
        os.chmod(tmp, p.stat().st_mode)
    os.replace(tmp, p)
