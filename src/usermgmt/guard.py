"""The last-enabled-Admin guard (MOD-005, REQ-038, ADR-004, DC-015).

Enforced in code only (no trigger or constraint). The caller must be inside the transaction of
the change (``ATOMIC_REQUESTS``). The connection is READ COMMITTED, so the order matters: lock the
enabled Admin rows first with ``SELECT ... FOR UPDATE``, then count the Admins that remain from
those locked rows. A count taken before the lock could be stale: of two requests that each demote
the other of two Admins, the second waits on the lock, then reads the committed result of the
first and sees that it would remove the last one.
"""

from __future__ import annotations

from django.db import connection

from accounts.models import User

ADMIN = "Admin"


def lock_enabled_admins() -> list[int]:
    """Lock the enabled Admin rows (key order, so lockers cannot deadlock); return their IDs."""
    if not connection.in_atomic_block:
        raise RuntimeError("the guard needs the transaction of the change")
    rows = (
        User.objects.select_for_update()
        .filter(role=ADMIN, is_enabled=True)
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    return list(rows)


def last_admin_guard(target_id: int) -> bool:
    """Return True when taking ``target_id`` out of the enabled Admins would leave none.

    Call it only for a change that removes the target from that set (a role other than Admin,
    or a disable). It locks first and counts after, as the module text describes.
    """
    locked = lock_enabled_admins()
    return not [pk for pk in locked if pk != target_id]
