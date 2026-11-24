"""One worker job at a time per user (MOD-007, SEC-045, DC-009).

A non-blocking ``flock`` on ``upload-<user_id>.lock`` in the temporary directory (a tmpfs in the
container), the same mechanism as the Argon2id slots (``accounts.slots``). The lock belongs to the
open file description, so it works between threads and between gunicorn processes, and the
system frees it if the process dies. A user who finds it taken gets ``UserBusy`` at once (the view
answers 429); nobody waits in a thread.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from django.conf import settings

from accounts.slots import try_lock, unlock


class UserBusy(Exception):  # noqa: N818 - a signal, not an error type
    """The user already has a job at the worker."""


def _lock_directory() -> Path:
    configured = getattr(settings, "TRACKER_UPLOAD_LOCK_DIR", "")
    return Path(configured) if configured else Path(tempfile.gettempdir())


@contextmanager
def user_worker_lock(user_id: int) -> Iterator[None]:
    """Hold the user's worker lock for the block, or raise ``UserBusy`` at once."""
    path = _lock_directory() / f"upload-{int(user_id)}.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    if not try_lock(fd):
        os.close(fd)
        raise UserBusy
    try:
        yield
    finally:
        try:
            unlock(fd)
        finally:
            os.close(fd)
