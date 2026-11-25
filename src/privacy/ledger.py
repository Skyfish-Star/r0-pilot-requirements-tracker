"""The anonymisation ledger (MOD-010, SEC-081, SEC-093, ADR-005).

An append-only text file ``anonymisations.jsonl`` on the named volume ``ledger``. Each line is
``{"user_id": N, "date": "<UTC time>"}`` and holds nothing personal. A line is appended only
after the anonymisation transaction has committed (``transaction.on_commit``), so a failed commit
never leaves a line (TM-008). Nothing from the ledger is applied without the operator's
confirmation (``post_restore``, INC-13); this module writes and reads it, reconciles it with the
database at start-up and owns the two values of the review gate ``ops_state.ledger_review``.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from django.conf import settings

from accounts.models import User
from opsmgmt import restore_state

logger = logging.getLogger("tracker.privacy")


def ledger_path() -> Path:
    return Path(str(settings.TRACKER_LEDGER_PATH))


def append(user_id: int, when: datetime | None = None) -> None:
    """Append one line, flush it and ``fsync`` before returning (append mode, never rewritten)."""
    moment = (when or datetime.now(UTC)).astimezone(UTC)
    line = json.dumps(
        {"user_id": int(user_id), "date": moment.strftime("%Y-%m-%dT%H:%M:%SZ")},
        separators=(", ", ": "),
    )
    descriptor = os.open(ledger_path(), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o640)
    with os.fdopen(descriptor, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def read_all() -> list[tuple[int, str]]:
    """Every ledger line as ``(user_id, date)``; a missing file is an empty ledger.

    A line that is not a JSON object with an integer ``user_id`` and a text ``date`` raises
    ``ValueError``: a damaged ledger must be seen by the operator, never skipped.
    """
    path = ledger_path()
    if not path.exists():
        return []
    entries: list[tuple[int, str]] = []
    with path.open(encoding="utf-8") as handle:
        for number, raw in enumerate(handle, start=1):
            if not raw.strip():
                continue
            try:
                record = json.loads(raw)
            except json.JSONDecodeError as error:
                raise ValueError(f"ledger line {number} is not valid") from error
            user_id = record.get("user_id") if isinstance(record, dict) else None
            date = record.get("date") if isinstance(record, dict) else None
            if (
                not isinstance(user_id, int)
                or isinstance(user_id, bool)
                or not isinstance(date, str)
            ):
                raise ValueError(f"ledger line {number} is not valid")
            entries.append((user_id, date))
    return entries


@dataclass
class Reconciliation:
    """What ``reconcile_on_start`` did: the IDs it appended and whether it closed the gate."""

    appended: list[int] = field(default_factory=list)
    unreviewed: bool = False


def mark_reviewed() -> None:
    """Set ``ledger_review`` to ``reviewed`` (called by ``post_restore`` after the confirmation)."""
    restore_state.set_value(restore_state.LEDGER_REVIEW, restore_state.REVIEWED)


def reconcile_on_start() -> Reconciliation:
    """Compare the ledger with the anonymised accounts (MOD-010, SEC-093, ADR-005).

    - An anonymised account that has no ledger line gets one (a crash between the commit and the
      append). A failure to write is logged and does not stop the start.
    - A ledger line whose account is not anonymised in the database (an older database was
      restored, or the line was injected) sets ``ledger_review`` to ``unreviewed``, which closes
      the restore gate until ``post_restore`` has been run. Nothing is applied here.
    - A ledger that cannot be parsed also sets ``unreviewed``: a damaged ledger must be seen by
      the operator. A ledger that cannot be read at all is logged and changes nothing.

    These are the only two values this module writes to ``ops_state`` (``unreviewed`` here,
    ``reviewed`` in ``mark_reviewed``).
    """
    result = Reconciliation()
    try:
        entries = read_all()
    except ValueError:
        logger.error("anonymisation ledger is damaged, the restore gate stays closed for review")
        restore_state.set_value(restore_state.LEDGER_REVIEW, restore_state.UNREVIEWED)
        result.unreviewed = True
        return result
    except OSError:
        logger.error("anonymisation ledger could not be read")
        return result

    listed = {user_id for user_id, _ in entries}
    anonymised = {
        int(pk) for pk in User.objects.filter(anonymised=True).values_list("pk", flat=True)
    }
    for user_id in sorted(anonymised - listed):
        try:
            append(user_id)
        except OSError:
            logger.error("anonymisation ledger line could not be added", extra={"user_id": user_id})
        else:
            result.appended.append(user_id)
    if listed - anonymised:
        restore_state.set_value(restore_state.LEDGER_REVIEW, restore_state.UNREVIEWED)
        result.unreviewed = True
    return result
