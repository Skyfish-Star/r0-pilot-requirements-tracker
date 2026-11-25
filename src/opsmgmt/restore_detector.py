"""The automatic restore detector (MOD-011, SD-03, SEC-085, DAT-012).

It compares ``GREATEST(MAX(item.updated_at), MAX(user_account.updated_at))`` with the value
``max_updated_seen`` that it stored earlier. ``ops_state`` is neither backed up nor restored
(ADR-005), so after an older ``tracker`` is restored the newest change is *lower* than the stored
value: the detector then closes the gate (``restore_state`` = ``pending``, reason ``detected``) and
writes the audit entry ``restore_detected`` (actor ``system``), even if ``begin_restore`` was never
run. Only the app runs it: the maintenance account has no rights on ``tracker``.

Rules, from DAT-012:

- It acts only while ``restore_state`` is present and ``clear``. A pending state is left alone
  (no repeated audit entries, no baseline written during a restore); ``post_restore`` writes the
  new baseline.
- An absent ``max_updated_seen`` is inserted with the computed value and a WARNING line, and
  nothing is flagged. If both maxima are NULL (an empty database) nothing is stored.
- The stored text is ``YYYY-MM-DD HH:MM:SS.ffffff`` in UTC. A stored value that cannot be read, or
  a database that has no data while a value is stored, counts as lower (fail closed).
- A higher value is stored with a conditional ``UPDATE`` that never moves the value backwards.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Final

from django.db import IntegrityError, transaction
from django.db.models import Max

import audit
from accounts.models import User
from audit.writer import SYSTEM
from items.models import Item
from opsmgmt import restore_state
from opsmgmt.models import OpsState

logger = logging.getLogger("tracker.restore")

TIMESTAMP_FORMAT: Final = "%Y-%m-%d %H:%M:%S.%f"

# Results of ``check``, for the tests and the log.
SKIPPED: Final = "skipped"  # the gate state is not ``clear`` (or absent): nothing to compare
EMPTY: Final = "empty"  # no baseline and no data yet; the next check retries
BASELINE: Final = "baseline"  # the baseline row was absent and has been inserted
CURRENT: Final = "current"  # nothing is older than the stored value
DETECTED: Final = "detected"  # the data is older than the stored value: the gate is now closed


def format_seen(moment: datetime) -> str:
    """The 26-character UTC text stored in ``max_updated_seen``."""
    return moment.astimezone(UTC).strftime(TIMESTAMP_FORMAT)


def parse_seen(text: str) -> datetime:
    """Read the stored text; ``ValueError`` if it is not a timestamp of that form."""
    return datetime.strptime(text, TIMESTAMP_FORMAT).replace(tzinfo=UTC)


def database_maximum() -> datetime | None:
    """The newest ``updated_at`` of the items and the accounts, or None if both are empty.

    Computed in Python from the two maxima: SQL ``GREATEST`` returns NULL as soon as one argument
    is NULL, which would hide the other table.
    """
    newest = [
        moment
        for moment in (
            Item.objects.aggregate(newest=Max("updated_at"))["newest"],
            User.objects.aggregate(newest=Max("updated_at"))["newest"],
        )
        if moment is not None
    ]
    return max(newest) if newest else None


def _insert_baseline(text: str) -> bool:
    try:
        with transaction.atomic():
            OpsState.objects.create(name=restore_state.MAX_UPDATED_SEEN, value=text)
    except IntegrityError:  # another worker inserted it first
        return False
    return True


def _close_gate() -> bool:
    """Set ``pending`` / ``detected`` and write the audit entry, once, in one transaction."""
    with transaction.atomic():
        changed = OpsState.objects.filter(
            name=restore_state.RESTORE_STATE, value=restore_state.CLEAR
        ).update(value=restore_state.PENDING)
        if not changed:  # another worker (or begin_restore) closed it already
            return False
        restore_state.set_value(restore_state.RESTORE_REASON, restore_state.REASON_DETECTED)
        audit.record("restore_detected", SYSTEM)
    return True


def check() -> str:
    """One detector pass; returns one of the result words above."""
    rows = restore_state.read_rows()
    if rows.get(restore_state.RESTORE_STATE) != restore_state.CLEAR:
        return SKIPPED
    newest = database_maximum()
    stored = rows.get(restore_state.MAX_UPDATED_SEEN)

    if stored is None:
        if newest is None:
            return EMPTY
        if _insert_baseline(format_seen(newest)):
            logger.warning("restore detector: the baseline max_updated_seen was absent, inserted")
        return BASELINE

    try:
        seen: datetime | None = parse_seen(stored)
    except ValueError:
        seen = None
    if seen is None or newest is None or newest < seen:
        if _close_gate():
            logger.warning("restore detector: the data is older than max_updated_seen, gate closed")
        return DETECTED
    if newest > seen:
        fresh = format_seen(newest)
        OpsState.objects.filter(name=restore_state.MAX_UPDATED_SEEN, value__lt=fresh).update(
            value=fresh
        )
    return CURRENT
