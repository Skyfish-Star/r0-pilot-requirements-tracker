"""The part of the rank service that capture needs (MOD-006, ADR-004, DC-015).

``place_last`` gives a new item the next rank of its level. Rank writes follow the lock-then-read
rule: first the ``priority_level`` row of the level is locked with ``SELECT ... FOR UPDATE`` (one
seeded row per level, so two concurrent captures into an empty level also serialise), then the
largest rank is read with a locking read, never from a value read before the lock. The connection
is READ COMMITTED, so a rank committed by a concurrent request is seen. Ranks of a level stay
exactly 1 to n: a new item takes the largest rank plus one.

``close_gap`` keeps the old level at 1 to n after an item left it (priority change, INC-08).
The moves and the renumber of a drag belong to INC-09 and extend this module.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from django.db import IntegrityError, OperationalError, transaction

from items.models import Item, PriorityLevel

DEADLOCK: Final = 1213  # MariaDB ER_LOCK_DEADLOCK
DUPLICATE_KEY: Final = 1062  # MariaDB ER_DUP_ENTRY


def lock_levels(*priority_ids: int) -> None:
    """Lock the level rows in ascending ``id`` order, so two crossing changes cannot deadlock."""
    for priority_id in sorted(set(priority_ids)):
        PriorityLevel.objects.select_for_update().get(pk=priority_id)


def place_last(priority_id: int) -> int:
    """The rank for a new last item of the level: the largest rank plus one (1 when empty).

    The level must be locked first (``lock_levels``); the maximum is a locking read.
    """
    top = (
        Item.objects.select_for_update()
        .filter(priority_id=priority_id)
        .order_by("-level_rank")
        .values_list("level_rank", flat=True)
        .first()
    )
    return 1 if top is None else int(top) + 1


def close_gap(priority_id: int, removed_rank: int) -> None:
    """Shift the items below ``removed_rank`` up by one so the level is 1 to n again.

    The level must be locked first. The rows are read with a locking read and moved one at a
    time in ascending rank order, so each target rank is the one just freed and the unique
    ``(priority_id, level_rank)`` index is never violated. Only ``level_rank`` is written: the
    version and the updated date of a shifted item stay as they are (DAT-004).
    """
    rows = list(
        Item.objects.select_for_update()
        .filter(priority_id=priority_id, level_rank__gt=removed_rank)
        .order_by("level_rank")
        .values_list("pk", "level_rank")
    )
    for pk, level_rank in rows:
        Item.objects.filter(pk=pk).update(level_rank=level_rank - 1)


def run_with_one_retry[T](operation: Callable[[], T]) -> T:
    """Run a rank write in its own savepoint; repeat it once after a deadlock or duplicate key.

    Any other database error, and a second failure, is raised to the caller.
    """
    try:
        with transaction.atomic():
            return operation()
    except OperationalError as error:
        if not error.args or error.args[0] != DEADLOCK:
            raise
    except IntegrityError as error:
        if not error.args or error.args[0] != DUPLICATE_KEY:
            raise
    with transaction.atomic():
        return operation()
