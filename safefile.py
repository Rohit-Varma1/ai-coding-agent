"""Crash-proof state files (Rohit, 2026-11-18, item 9: "Crash-proof state").

ai keeps its state in small files that several processes touch at once: the job runner, the page's server, each job
and its teammate. Plain read-modify-write loses an update when two writers race, and a write cut short by a crash
leaves half a file. Everything here takes a lock file beside the target (flock: freed by the OS if the holder dies)
and writes whole files by rename, so a reader sees the old file or the new one, never a torn one.

  update_json(path, fn)   read, change, write back, under the lock
  write_atomic(path, text)
  append_line(path, line) one line onto a log or an inbox, under the same lock its reader takes
  rewrite_lines(path, keep)
  locked(path)            the lock itself, for a reader that renames the file away (agent.take_messages)
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
from pathlib import Path


def lock_path(path: Path) -> Path:
    return path.with_name(f".{path.name}.lock")


@contextlib.contextmanager
def locked(path: Path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path(path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def write_atomic(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {} if default is None else default


class TypeChange(ValueError):
    """update_json refused a change that would replace a file's dict (or list) with another kind of value."""


def update_json(path: Path, fn, default=None, indent: int | None = 2, retype: bool = False):
    """fn(data) changes data in place or returns the new value; the result is written back atomically.
    A file that held a dict (or a list) is never written back as another kind of value: TypeChange is raised and
    nothing is written (2026-11-24: a callback that returned a list of the entries it removed replaced his whole
    team-picks.json with that list). retype: the caller turns a wrong kind of file into its own on purpose (aside.py)."""
    path = Path(path)
    with locked(path):
        try:
            data = json.loads(path.read_text())
            held = type(data) if isinstance(data, (dict, list)) else None
        except (OSError, ValueError):
            data, held = ({} if default is None else default), None
        got = fn(data)
        data = data if got is None else got
        if held is not None and not retype and not isinstance(data, held):
            raise TypeChange(f"{path.name} holds a {held.__name__}; this change would make it a {type(data).__name__}, "
                             f"so nothing was written")
        write_atomic(path, json.dumps(data, indent=indent))
        return data


def append_line(path: Path, line: str) -> None:
    path = Path(path)
    with locked(path):
        with open(path, "a") as f:
            f.write(line if line.endswith("\n") else line + "\n")
            f.flush()


def rewrite_lines(path: Path, keep) -> None:
    """Keep only the lines keep(line) accepts (the file is left out when none are kept)."""
    path = Path(path)
    with locked(path):
        try:
            lines = path.read_text().splitlines(True)
        except OSError:
            return
        kept = [ln for ln in lines if keep(ln)]
        if kept:
            write_atomic(path, "".join(kept))
        else:
            path.unlink(missing_ok=True)
