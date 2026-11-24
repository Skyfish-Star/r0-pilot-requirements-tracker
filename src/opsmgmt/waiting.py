"""Operator commands wait for an Argon2id slot instead of refusing (software design, issue 12).

The web process answers 429 at once when both slots are taken; a command is run by a person and
can wait. It gives up after ``timeout`` seconds so a stuck container is reported, not hidden.
"""

from __future__ import annotations

import time

from accounts.passwords import hash_password
from accounts.slots import SlotsBusy


def hash_when_free(password: str, *, timeout: float = 60.0, pause: float = 0.25) -> str:
    """Hash ``password`` with Argon2id, waiting for a free slot; ``SlotsBusy`` after ``timeout``."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            return hash_password(password)
        except SlotsBusy:
            if time.monotonic() >= deadline:
                raise
            time.sleep(pause)
