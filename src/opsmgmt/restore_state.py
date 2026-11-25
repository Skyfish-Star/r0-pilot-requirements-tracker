"""The restore state in ``tracker_ops.ops_state`` and the gate decision (MOD-011, DAT-012).

Rows: ``restore_state`` (``clear`` or ``pending``), ``restore_reason`` (``none``, ``manual``,
``detected``), ``ledger_review`` (``reviewed`` or ``unreviewed``) and ``max_updated_seen`` (a
timestamp text, written by the detector). The gate **fails closed**: a missing row or any value
outside the lists below closes it, because the maintenance account can delete rows of this schema
and a deleted row must never open the gate (DC-013).

``decide`` is pure, so the rule is tested without a database. Only ``post_restore`` sets
``restore_state`` to ``clear`` (and the reason to ``none``); ``begin_restore`` and the detector set
``pending``; the ledger code (MOD-010) writes only ``unreviewed`` and ``reviewed``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from django.db import IntegrityError, transaction

from opsmgmt.models import OpsState

RESTORE_STATE: Final = "restore_state"
RESTORE_REASON: Final = "restore_reason"
MAX_UPDATED_SEEN: Final = "max_updated_seen"
LEDGER_REVIEW: Final = "ledger_review"

CLEAR: Final = "clear"
PENDING: Final = "pending"
STATES: Final = (CLEAR, PENDING)

REASON_NONE: Final = "none"
REASON_MANUAL: Final = "manual"
REASON_DETECTED: Final = "detected"
REASONS: Final = (REASON_NONE, REASON_MANUAL, REASON_DETECTED)

REVIEWED: Final = "reviewed"
UNREVIEWED: Final = "unreviewed"
REVIEWS: Final = (REVIEWED, UNREVIEWED)

# What the log line and the ``post_restore`` output print when a gate row is absent or unknown.
UNKNOWN: Final = "unknown"
# What the log line prints when only the ledger review closes the gate (not a restore reason).
LEDGER_REASON: Final = "ledger_review"


@dataclass(frozen=True)
class Gate:
    """The decision for one request: ``closed`` and the ``reason`` the operator reads in the log."""

    closed: bool
    reason: str


def decide(rows: Mapping[str, str]) -> Gate:
    """Apply the fail-closed rule to the rows that were read (absent names are not in ``rows``)."""
    state = rows.get(RESTORE_STATE)
    reason = rows.get(RESTORE_REASON)
    review = rows.get(LEDGER_REVIEW)
    if state not in STATES or reason not in REASONS or review not in REVIEWS:
        return Gate(True, UNKNOWN)
    if state == PENDING:
        return Gate(True, str(reason))
    if review == UNREVIEWED:
        return Gate(True, LEDGER_REASON)
    return Gate(False, str(reason))


def read_rows() -> dict[str, str]:
    """Every row of ``ops_state`` as ``{name: value}`` (one query)."""
    return dict(OpsState.objects.values_list("name", "value"))


def gate() -> Gate:
    return decide(read_rows())


def is_pending() -> bool:
    """True while the gate is closed for any reason; fails closed (MOD-001, MOD-011)."""
    return gate().closed


def set_value(name: str, value: str) -> None:
    """Write one row, inserting it when it is absent. The database checks the value (DAT-012).

    ``QuerySet.update`` reports matched rows on this connection (Django sets ``FOUND_ROWS``), so
    an unchanged value still counts as found. ``updated_at`` is never written: the database moves
    it (``ON UPDATE``).
    """
    if OpsState.objects.filter(name=name).update(value=value):
        return
    try:
        with transaction.atomic():
            OpsState.objects.create(name=name, value=value)
    except IntegrityError:  # another process inserted it first
        OpsState.objects.filter(name=name).update(value=value)


def set_pending(reason: str) -> None:
    """Close the gate with ``reason`` (``manual`` or ``detected``)."""
    if reason not in (REASON_MANUAL, REASON_DETECTED):
        raise ValueError("a restore is pending only for the reason manual or detected")
    set_value(RESTORE_STATE, PENDING)
    set_value(RESTORE_REASON, reason)
