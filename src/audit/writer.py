"""The single audit writer (MOD-009, ADR-010, SEC-046 to SEC-048).

``record`` writes inside the caller's transaction, so a change and its audit row commit or roll
back together; if the insert fails the change fails (fail closed). ``record_after_refusal``
writes events that record a refusal; they must survive the rollback that ``ATOMIC_REQUESTS``
performs on an exception, so it is called after the atomic block (the 403 handler, the login
view's return path). If it is called inside an atomic block anyway it uses a separate short-lived
connection, so the row is still committed. A failure to write a refusal is logged and never
raised, so the response is still sent.

Only internal IDs, fixed codes and field names are stored: no login name, no content, and an
address only on ``login_failure`` and ``throttle`` (ck_audit_address_only).
"""

from __future__ import annotations

import ipaddress
import logging
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from django.db import connection

from audit.codes import (
    ACTION_CODES,
    ACTOR_TYPES,
    ADDRESS_ACTIONS,
    DETAIL_NAMES,
    OUTCOMES,
    ROLE_DETAILS,
    TARGET_TYPES,
)

logger = logging.getLogger("tracker.audit")

# `actor` is a user object, or one of these words. "address" needs the `address` argument.
OPERATOR = "operator"
SYSTEM = "system"
ADDRESS = "address"

_INSERT_SQL = (
    "INSERT INTO `tracker_audit`.`audit_log` "
    "(occurred_at, actor_type, actor_user_id, actor_address, action, target_type, target_id, "
    "outcome, detail) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
)


def _build_row(
    action: str,
    actor: Any,
    target: tuple[str, int] | None,
    outcome: str,
    address: bytes | str | None,
    detail: Iterable[str] | None,
) -> tuple[Any, ...]:
    if action not in ACTION_CODES:
        raise ValueError("unknown audit action")
    if outcome not in OUTCOMES:
        raise ValueError("unknown audit outcome")

    actor_user_id: int | None = None
    packed: bytes | None = None
    if actor in (OPERATOR, SYSTEM):
        actor_type = str(actor)
    elif actor == ADDRESS:
        actor_type = ADDRESS
        if address is None:
            raise ValueError("an address actor needs an address")
        packed = (
            ipaddress.ip_address(address).packed if isinstance(address, str) else bytes(address)
        )
        if len(packed) not in (4, 16):
            raise ValueError("invalid address length")
    else:
        actor_type = "user"
        actor_user_id = int(actor.pk)
    if actor_type not in ACTOR_TYPES:  # pragma: no cover - guarded above
        raise ValueError("unknown actor type")
    if (actor_type == ADDRESS) != (action in ADDRESS_ACTIONS):
        raise ValueError("a client address is stored only on login_failure and throttle")
    if actor_type != ADDRESS and address is not None:
        raise ValueError("an address needs the address actor")

    target_type: str | None = None
    target_id: int | None = None
    if target is not None:
        target_type, target_id = target
        if target_type not in TARGET_TYPES:
            raise ValueError("unknown audit target type")

    detail_text: str | None = None
    if detail is not None:
        names = list(detail)
        if not names or any(name not in DETAIL_NAMES for name in names):
            raise ValueError("detail holds only allowlisted field names")
        detail_text = ",".join(names)
    roles = set(ROLE_DETAILS.values())
    if action == "role_change":
        if detail_text not in roles:
            raise ValueError("role_change records exactly one new role")
    elif detail_text is not None and roles & set(detail_text.split(",")):
        raise ValueError("a role detail belongs to role_change only")

    return (
        # DATETIME(6) in UTC; a raw cursor needs a naive value (the ORM would strip the zone).
        datetime.now(UTC).replace(tzinfo=None),
        actor_type,
        actor_user_id,
        packed,
        action,
        target_type,
        target_id,
        outcome,
        detail_text,
    )


def record(
    action: str,
    actor: Any,
    target: tuple[str, int] | None = None,
    outcome: str = "success",
    address: bytes | str | None = None,
    detail: Iterable[str] | None = None,
) -> None:
    """Write one audit row in the caller's transaction (a failure raises and rolls back)."""
    row = _build_row(action, actor, target, outcome, address, detail)
    with connection.cursor() as cursor:
        cursor.execute(_INSERT_SQL, row)


def record_after_refusal(
    action: str,
    actor: Any,
    target: tuple[str, int] | None = None,
    outcome: str = "refused",
    address: bytes | str | None = None,
    detail: Iterable[str] | None = None,
) -> bool:
    """Write a refusal event outside the request transaction; return whether it was stored."""
    try:
        row = _build_row(action, actor, target, outcome, address, detail)
        if connection.in_atomic_block:
            separate = connection.copy()
            try:
                with separate.cursor() as cursor:
                    cursor.execute(_INSERT_SQL, row)
            finally:
                separate.close()
        else:
            with connection.cursor() as cursor:
                cursor.execute(_INSERT_SQL, row)
    except Exception:
        logger.error("audit refusal event could not be written", extra={"audit_action": action})
        return False
    return True
