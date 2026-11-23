"""The Argon2id slot guard (MOD-004, SEC-088, ADR-002, PF-024).

Each hash or verify takes 64 MiB, so at most two run at once per container, however many gunicorn
processes there are. The slots are two lock files in the temporary directory (a tmpfs in the
container) taken with a non-blocking ``flock``; a lock belongs to the open file description, so
it is shared between processes and between threads of one process. A request that finds both
slots taken gets ``SlotsBusy`` at once (the view answers 429) and never waits in a thread.
"""

from __future__ import annotations

import os
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Final

from django.conf import settings

SLOT_COUNT: Final = 2


class SlotsBusy(Exception):
    """Both Argon2id slots are taken."""


def _slot_directory() -> Path:
    configured = getattr(settings, "TRACKER_SLOT_DIR", "")
    return Path(configured) if configured else Path(tempfile.gettempdir())


def _try_lock(fd: int) -> bool:
    if sys.platform == "win32":  # development PC only; the container is Linux
        import msvcrt

        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock(fd: int) -> None:
    if sys.platform == "win32":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        return
    import fcntl

    fcntl.flock(fd, fcntl.LOCK_UN)


@contextmanager
def hash_slot() -> Iterator[None]:
    """Hold one Argon2id slot for the duration of the block, or raise ``SlotsBusy`` at once."""
    directory = _slot_directory()
    for number in range(SLOT_COUNT):
        fd = os.open(directory / f"tracker-hash-slot-{number}.lock", os.O_RDWR | os.O_CREAT, 0o600)
        if _try_lock(fd):
            try:
                yield
            finally:
                try:
                    _unlock(fd)
                finally:
                    os.close(fd)
            return
        os.close(fd)
    raise SlotsBusy
