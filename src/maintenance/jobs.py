"""Shared parts of the maintenance jobs (MOD-013, ADR-005, ADR-010, SEC-095).

The jobs use raw, parameterised SQL on fixed, schema-qualified table names, because the
maintenance container has no models (``settings_maint`` lists no app with tables) and its two
database accounts can only SELECT and DELETE: ``maint`` on ``tracker_ops`` and ``audit_retention``
on ``tracker_audit``. In the maintenance container ``DATABASES["default"]`` is the ``maint``
account and ``DATABASES["audit"]`` the ``audit_retention`` account; the two ``TRACKER_MAINT_*``
settings name them, and the tests point them at accounts with the same grants.

Every deletion is a batch of at most ``BATCH`` rows, repeated until a batch comes back short, so
no statement holds locks for long after a flood of rows.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any, Final

from django.conf import settings
from django.db import connections
from django.utils import timezone

BATCH: Final = 5000


def ops_alias() -> str:
    """The connection of the ``maint`` account (``tracker_ops``)."""
    return str(getattr(settings, "TRACKER_MAINT_OPS_ALIAS", "default"))


def audit_alias() -> str:
    """The connection of the ``audit_retention`` account (``tracker_audit``)."""
    return str(getattr(settings, "TRACKER_MAINT_AUDIT_ALIAS", "default"))


def utc_now() -> datetime:
    """The job clock as a naive UTC value, which is what a raw cursor needs for DATETIME(6)."""
    now: datetime = timezone.now()
    return now.astimezone(UTC).replace(tzinfo=None)


def delete_in_batches(alias: str, statement: str, cutoff: datetime) -> int:
    """Run ``statement`` (``DELETE ... WHERE <column> < %s LIMIT %s``) until a batch is short."""
    total = 0
    with connections[alias].cursor() as cursor:
        while True:
            cursor.execute(statement, [cutoff, BATCH])
            deleted = int(cursor.rowcount)
            total += deleted
            if deleted < BATCH:
                return total


@contextlib.contextmanager
def job_lock(alias: str, name: str) -> Iterator[bool]:
    """Hold the named server-side lock for the block; yield False if another run holds it.

    ``GET_LOCK`` with a zero timeout never waits, so a second run that starts while the first is
    working does nothing and says so. The lock belongs to the connection and is released at the
    end of the block, or by the server when the connection dies. It needs no database privilege.
    """
    connection: Any = connections[alias]
    with connection.cursor() as cursor:
        cursor.execute("SELECT GET_LOCK(%s, 0)", [name])
        row = cursor.fetchone()
    held = row is not None and row[0] == 1
    try:
        yield held
    finally:
        if held:
            with connection.cursor() as cursor:
                cursor.execute("SELECT RELEASE_LOCK(%s)", [name])
