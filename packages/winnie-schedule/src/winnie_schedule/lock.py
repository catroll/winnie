"""A cross-process lock for one schedule tree.

The console API and the calendar bridge are separate processes. Each edit is a
read-modify-write of a week file, and a move between weeks touches two files.
The service's ``threading.Lock`` only covers its own process, so both sides
take an advisory ``flock`` on the ``work/`` directory itself. Locking the
directory avoids a lock file that would show up in the WLB git status.

The lock is advisory: a process that edits a week file without going through
this module is not blocked. The CLI and both services do go through it.
"""

from __future__ import annotations

import fcntl
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


class ScheduleLockError(RuntimeError):
    """The schedule tree is locked by another writer."""


@contextmanager
def tree_lock(root: Path, *, blocking: bool = True) -> Iterator[Path]:
    """Hold an exclusive lock on ``<root>/work`` for the duration of the block.

    ``blocking=False`` raises :class:`ScheduleLockError` immediately instead
    of waiting. The descriptor is closed (and the lock released) on exit.
    """
    work = Path(root).expanduser() / "work"
    if not work.is_dir():
        raise ScheduleLockError(f"{work} is not a directory")
    fd = os.open(work, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        flags = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
        try:
            fcntl.flock(fd, flags)
        except BlockingIOError as exc:
            raise ScheduleLockError(f"another writer holds the lock on {work}") from exc
        yield work
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)
