"""Item capture and the compare-and-increment change (MOD-006, ADR-004, SEC-099, SD-01).

``capture`` and ``change`` write the item and its audit entry in the caller's transaction (one
savepoint each), so a failed audit insert rolls the item back (fail closed, ADR-010). The audit
entry names the changed fields and never a value (SEC-048).

``change`` takes the item row with ``SELECT ... FOR UPDATE`` first and compares the version of the
locked row (lock-then-read, DC-015); the ``UPDATE`` also carries ``WHERE version = ?``, the
compare-and-increment of REQ-029. A stale version raises ``StaleVersion`` with the locked current
row so API-012 can show the current values; nothing is written and no audit entry exists.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from django.db import transaction
from django.db.models import F
from django.utils import timezone

import audit
from items import rank
from items.models import Item
from policy.rules import NEW, editable_fields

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
