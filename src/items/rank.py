"""The part of the rank service that capture needs (MOD-006, ADR-004, DC-015).

``place_last`` gives a new item the next rank of its level. Rank writes follow the lock-then-read
rule: first the ``priority_level`` row of the level is locked with ``SELECT ... FOR UPDATE`` (one
seeded row per level, so two concurrent captures into an empty level also serialise), then the
largest rank is read with a locking read, never from a value read before the lock. The connection
is READ COMMITTED, so a rank committed by a concurrent request is seen. Ranks of a level stay
exactly 1 to n: a new item takes the largest rank plus one.

``close_gap`` keeps the old level at 1 to n after an item left it (priority change, INC-08).
``move_to`` (drag, API-016) and ``move_step`` (Up and Down, API-017) plan the new order of the
level with the pure function ``reorder`` and write it with the two-step renumber of ADR-004: the
rows that change rank first move up by 100,000 with one ``F()`` update, so the unique
``(priority_id, level_rank)`` index never sees a duplicate, then each row gets its final rank.
Only ``level_rank`` is written here: the version and the updated date of a row whose rank only
shifted stay as they are (DAT-004); the service bumps the moved item itself.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final

from django.db import IntegrityError, OperationalError, transaction
from django.db.models import F

from items.models import Item, PriorityLevel

DEADLOCK: Final = 1213  # MariaDB ER_LOCK_DEADLOCK
DUPLICATE_KEY: Final = 1062  # MariaDB ER_DUP_ENTRY
SHIFT: Final = 100_000  # the temporary offset of the two-step renumber (ADR-004, ck_item_rank)


class PositionOutOfRange(ValueError):  # noqa: N818 - a signal, not an error type
    """The position is not within 1 to the size of the level (checked under the lock)."""


@dataclass(frozen=True)
class MoveResult:
    """Where the item is after a move: 1-based ``position`` of ``size`` items; ``changed`` is
    False when nothing was written (already there, or at the top or bottom for a step)."""

    position: int
    size: int
    changed: bool


def reorder(order: Sequence[int], pk: int, position: int) -> list[int]:
    """The level order (ids, first to last) after ``pk`` moves to the 1-based ``position``.

    Pure: no database. Raises ``PositionOutOfRange`` outside 1 to ``len(order)`` and
    ``LookupError`` when ``pk`` is not in the level.
    """
    if pk not in order:
        raise LookupError("item is not in the level")
    if not 1 <= position <= len(order):
        raise PositionOutOfRange(position)
    rest = [other for other in order if other != pk]
    rest.insert(position - 1, pk)
    return rest


def ranks_of(order: Sequence[int]) -> dict[int, int]:
    """The ranks a level order stands for: exactly 1 to n, first item 1 (pure)."""
    return {pk: index for index, pk in enumerate(order, start=1)}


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


def _locked_rows(priority_id: int) -> list[tuple[int, int]]:
    """``(id, level_rank)`` of the level in rank order, a locking read (after the level lock)."""
    rows = (
        Item.objects.select_for_update()
        .filter(priority_id=priority_id)
        .order_by("level_rank")
        .values_list("pk", "level_rank")
    )
    return [(int(pk), int(level_rank)) for pk, level_rank in rows]


def _write_order(rows: list[tuple[int, int]], order: Sequence[int]) -> None:
    """Give the level the ranks 1 to n of ``order`` (the two-step renumber of ADR-004).

    Only rows whose rank differs are written. Step one moves them all up by ``SHIFT`` with one
    ``F()`` update (no collision: a level never holds that many items), step two gives each its
    final rank. ``order`` must hold exactly the ids of the level (fail closed otherwise).
    """
    stored = dict(rows)
    if sorted(order) != sorted(stored):
        raise RuntimeError("the new order is not the set of rows of the level")
    final = ranks_of(order)
    changing = [pk for pk in order if stored[pk] != final[pk]]
    if not changing:
        return
    Item.objects.filter(pk__in=changing).update(level_rank=F("level_rank") + SHIFT)
    for pk in changing:
        Item.objects.filter(pk=pk).update(level_rank=final[pk])


def renumber(priority_id: int) -> None:
    """Rewrite the level as exactly 1 to n in its current order (the level must be locked)."""
    rows = _locked_rows(priority_id)
    _write_order(rows, [pk for pk, _ in rows])


def move_to(item: Item, position: int) -> MoveResult:
    """Put ``item`` at the 1-based ``position`` of its level; the level must be locked.

    The position is checked against the size read under the lock (``PositionOutOfRange``).
    """
    rows = _locked_rows(item.priority_id)
    order = [pk for pk, _ in rows]
    new_order = reorder(order, int(item.pk), position)
    current = order.index(int(item.pk)) + 1
    _write_order(rows, new_order)
    return MoveResult(position=position, size=len(order), changed=position != current)


def move_step(item: Item, step: int) -> MoveResult:
    """Move ``item`` one place up (``-1``) or down (``+1``); the level must be locked.

    At the top or bottom nothing is written and ``changed`` is False.
    """
    if step not in (-1, 1):
        raise ValueError("a step is one place")
    rows = _locked_rows(item.priority_id)
    order = [pk for pk, _ in rows]
    current = order.index(int(item.pk)) + 1
    target = current + step
    if not 1 <= target <= len(order):
        return MoveResult(position=current, size=len(order), changed=False)
    _write_order(rows, reorder(order, int(item.pk), target))
    return MoveResult(position=target, size=len(order), changed=True)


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
