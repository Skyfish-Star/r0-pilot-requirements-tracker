"""Item capture and the compare-and-increment change (MOD-006, ADR-004, SEC-099, SD-01).

``capture`` and ``change`` write the item and its audit entry in the caller's transaction (one
savepoint each), so a failed audit insert rolls the item back (fail closed, ADR-010). The audit
entry names the changed fields and never a value (SEC-048).

``change`` takes the item row with ``SELECT ... FOR UPDATE`` first and compares the version of the
locked row (lock-then-read, DC-015); the ``UPDATE`` also carries ``WHERE version = ?``, the
compare-and-increment of REQ-029. A stale version raises ``StaleVersion`` with the locked current
row so API-012 can show the current values; nothing is written and no audit entry exists.

``change_status``, ``change_priority`` and ``change_assignee`` (API-013 to API-015) follow the same
pattern: lock, compare the version of the locked row, re-check the right on the locked row, write
with ``WHERE version = ?`` and write the audit entry in the same savepoint.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Final

from django.db import transaction
from django.db.models import F
from django.utils import timezone

import audit
from accounts.models import User
from items import rank
from items.models import Item
from policy.rules import NEW, allowed_transition, can, editable_fields

# Priority level names and their `priority_level.id` (DAT-003: ascending id is the list order).
PRIORITY_IDS: Final = {"Critical": 1, "High": 2, "Medium": 3, "Low": 4}
TYPES: Final = ("requirement", "bug")
BUG_FIELDS: Final = ("bug_steps", "bug_expected", "bug_actual")


class StaleVersion(Exception):  # noqa: N818 - a signal, not an error type
    """The submitted version is not the stored one; ``current`` is the locked row."""

    def __init__(self, current: Item) -> None:
        super().__init__("stale version")
        self.current = current


class RightsLost(Exception):  # noqa: N818 - a signal, not an error type
    """The user may no longer edit the item as it is now (checked on the locked row)."""


class InvalidAssignee(Exception):  # noqa: N818 - a signal, not an error type
    """The chosen user does not exist or is not enabled (checked under the user row lock)."""


def capture(user: Any, data: Mapping[str, Any]) -> Item:
    """Create an item in status New at the last rank of its level; audit ``item_create``.

    Reporter, created date, status, rank and version come from server state, never from ``data``
    (REQ-005, REQ-006).
    """
    priority_id = PRIORITY_IDS[data["priority"]]
    now = timezone.now()

    def operation() -> Item:
        rank.lock_levels(priority_id)
        level_rank = rank.place_last(priority_id)
        item: Item = Item.objects.create(
            type=data["type"],
            title=data["title"],
            description=data["description"],
            bug_steps=data.get("bug_steps"),
            bug_expected=data.get("bug_expected"),
            bug_actual=data.get("bug_actual"),
            priority_id=priority_id,
            status=NEW,
            level_rank=level_rank,
            reporter_id=user.pk,
            version=1,
            created_at=now,
            updated_at=now,
        )
        audit.record("item_create", user, ("item", int(item.pk)))
        return item

    created: Item = rank.run_with_one_retry(operation)
    return created


def change(user: Any, item_id: int, expected_version: int, values: Mapping[str, Any]) -> list[str]:
    """Apply the edit ``values`` to the item if its version is ``expected_version``.

    Returns the names of the fields that changed (empty: nothing to save, nothing written). Only
    fields the user may edit on the locked row are applied. Raises ``StaleVersion`` or
    ``RightsLost``.
    """
    with transaction.atomic():
        current = Item.objects.select_for_update().get(pk=item_id)
        allowed = editable_fields(user, current)
        if not allowed:
            raise RightsLost
        if current.version != expected_version:
            raise StaleVersion(current)
        new_values = {name: value for name, value in values.items() if name in allowed}
        changed = [name for name, value in new_values.items() if getattr(current, name) != value]
        if not changed:
            return []
        updated = Item.objects.filter(pk=item_id, version=expected_version).update(
            **{name: new_values[name] for name in changed},
            version=F("version") + 1,
            updated_at=timezone.now(),
        )
        if updated != 1:  # cannot happen under the row lock; fail closed
            raise StaleVersion(current)
        audit.record("item_edit", user, ("item", item_id), detail=changed)
        return changed


def _bump(item_id: int, expected_version: int, **values: Any) -> None:
    """Write the item's own fields, bump the version and the date (compare-and-increment)."""
    updated = Item.objects.filter(pk=item_id, version=expected_version).update(
        **values, version=F("version") + 1, updated_at=timezone.now()
    )
    if updated != 1:  # cannot happen under the row lock; fail closed
        raise RuntimeError("compare-and-increment matched no row")


def change_status(user: Any, item_id: int, expected_version: int, to: str) -> None:
    """Move the item to ``to`` if the version matches and the table allows it for the user now.

    Version first (a second click on the same move is a stale request, not a refusal), then
    ``allowed_transition`` on the locked row (SEC-029). Raises ``StaleVersion`` or ``RightsLost``.
    Priority and rank are not touched, also when a Completed item is reopened (REQ-024).
    """
    with transaction.atomic():
        current = Item.objects.select_for_update().get(pk=item_id)
        if current.version != expected_version:
            raise StaleVersion(current)
        if not allowed_transition(user, current, to):
            raise RightsLost
        _bump(item_id, expected_version, status=to)
        audit.record("status_change", user, ("item", item_id), detail=["status"])


def change_priority(user: Any, item_id: int, expected_version: int, priority: str) -> None:
    """Put the item last in the level ``priority``; both levels stay 1 to n (REQ-014, REQ-015).

    The level rows of the old and the new level are locked in ascending id order before the item
    row is read. The old level comes from an unlocked read; if the locked item is in another level
    by then, a concurrent change won and the request is stale. The same level is a no-op: nothing
    is written. One retry after a deadlock or a duplicate key (``rank.run_with_one_retry``).
    """
    new_id = PRIORITY_IDS[priority]
    guessed = int(Item.objects.values_list("priority_id", flat=True).get(pk=item_id))

    def operation() -> None:
        rank.lock_levels(guessed, new_id)
        current = Item.objects.select_for_update().get(pk=item_id)
        if current.version != expected_version or current.priority_id != guessed:
            raise StaleVersion(current)
        if not can(user, "set_priority", current):
            raise RightsLost
        if current.priority_id == new_id:
            return
        new_rank = rank.place_last(new_id)
        _bump(item_id, expected_version, priority_id=new_id, level_rank=new_rank)
        rank.close_gap(guessed, current.level_rank)
        audit.record("priority_change", user, ("item", item_id), detail=["priority", "rank"])

    rank.run_with_one_retry(operation)


def _change_rank(
    user: Any, item_id: int, expected_version: int, mover: Callable[[Item], rank.MoveResult]
) -> rank.MoveResult:
    """Lock the level and the item, compare the version, then let ``mover`` reorder the level.

    Order on the locked rows (CD-07 by analogy): the version first, so a request built on an old
    state is stale (409) and never a refusal; then the right on the locked row. The level of the
    item comes from an unlocked read (the lock needs the id first); if the locked item is in
    another level by then, a concurrent priority change won and the request is stale. Only a
    move that changes the order bumps the item's version and date and writes ``rank_change``;
    items that only shifted are not touched (DAT-004). One retry after a deadlock or duplicate key.
    """
    guessed = int(Item.objects.values_list("priority_id", flat=True).get(pk=item_id))

    def operation() -> rank.MoveResult:
        rank.lock_levels(guessed)
        current = Item.objects.select_for_update().get(pk=item_id)
        if current.version != expected_version or current.priority_id != guessed:
            raise StaleVersion(current)
        if not can(user, "set_rank", current):
            raise RightsLost
        result = mover(current)
        if result.changed:
            _bump(item_id, expected_version)
            audit.record("rank_change", user, ("item", item_id), detail=["rank"])
        return result

    return rank.run_with_one_retry(operation)


def change_rank(user: Any, item_id: int, expected_version: int, position: int) -> rank.MoveResult:
    """Drag: put the item at ``position`` of its level (API-016).

    Raises ``StaleVersion``, ``RightsLost`` or ``rank.PositionOutOfRange``.
    """
    return _change_rank(
        user, item_id, expected_version, lambda current: rank.move_to(current, position)
    )


def step_rank(user: Any, item_id: int, expected_version: int, step: int) -> rank.MoveResult:
    """Up (``-1``) or Down (``+1``): move the item one place in its level (API-017)."""
    return _change_rank(
        user, item_id, expected_version, lambda current: rank.move_step(current, step)
    )


def change_assignee(
    user: Any, item_id: int, expected_version: int, assignee_id: int | None
) -> None:
    """Set or clear the assignee (REQ-017); only an enabled user may be set (REQ-018).

    The chosen user row is locked and read in the same transaction, so a disable that commits
    first is seen. Setting the assignee that is already set writes nothing.
    """
    with transaction.atomic():
        current = Item.objects.select_for_update().get(pk=item_id)
        if current.version != expected_version:
            raise StaleVersion(current)
        if not can(user, "set_assignee", current):
            raise RightsLost
        if assignee_id is not None:
            chosen = User.objects.select_for_update().filter(pk=assignee_id, is_enabled=True)
            if chosen.first() is None:  # a locking read (``exists()`` would drop the lock)
                raise InvalidAssignee
        if current.assignee_id == assignee_id:
            return
        _bump(item_id, expected_version, assignee_id=assignee_id)
        audit.record("assignee_change", user, ("item", item_id), detail=["assignee"])
