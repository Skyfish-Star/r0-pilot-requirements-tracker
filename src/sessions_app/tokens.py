"""Single-use action tokens (MOD-003, DAT-014, DC-001, DC-016).

``issue_token`` stores the SHA-256 of a 128-bit value. ``consume_token`` is one atomic ``DELETE``
inside the action's transaction: of two concurrent requests with the same token the second waits
on the row lock and then deletes nothing, and a rollback of the action restores the row.
A consumed, missing, expired or mismatched token cannot be told apart (one DELETE, no trace), so
the ``ConflictError`` code follows the purpose, which follows the endpoint (software design,
table ``conflict_messages``).
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta
from typing import Any, Final

from django.db import connection, transaction
from django.utils import timezone

from sessions_app.models import ActionToken
from tracker.errors import ConflictError

TOKEN_LIFETIME: Final = timedelta(minutes=5)

# Purposes allowed by ck_token_purpose, each with the conflict code of its consuming endpoint:
# API-023 (new_user) and API-027 (reset-password) show a one-time temporary password and answer
# `already_submitted`; API-025, API-028 and API-030 answer `confirm_expired`.
PURPOSE_CONFLICT_CODES: Final = {
    "new_user": "already_submitted",
    "reset-password": "already_submitted",
    "disable": "confirm_expired",
    "reset-mfa": "confirm_expired",
    "anonymise": "confirm_expired",
}

_CONSUME_SQL: Final = (
    "DELETE FROM `tracker_ops`.`action_token` "
    "WHERE token_hash = %s AND user_id = %s AND purpose = %s AND target_id <=> %s "
    "AND expires_at > CURRENT_TIMESTAMP(6)"
)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _check_purpose(purpose: str, target: int | None) -> None:
    if purpose not in PURPOSE_CONFLICT_CODES:
        raise ValueError("unknown token purpose")
    if (purpose == "new_user") != (target is None):
        raise ValueError("token target does not match its purpose")


def issue_token(user: Any, purpose: str, target: int | None = None) -> str:
    """Return a new 128-bit token for ``user`` and ``purpose``; any earlier one is replaced.

    The delete and the insert run in one transaction (a savepoint inside the request's
    transaction), so both succeed or both roll back.
    """
    _check_purpose(purpose, target)
    value = secrets.token_urlsafe(16)
    now = timezone.now()
    with transaction.atomic():
        ActionToken.objects.filter(user_id=user.pk, purpose=purpose).delete()
        ActionToken.objects.create(
            token_hash=_hash(value),
            user_id=user.pk,
            purpose=purpose,
            target_id=target,
            created_at=now,
            expires_at=now + TOKEN_LIFETIME,
        )
    return value


def consume_token(user: Any, purpose: str, target: int | None, value: object) -> None:
    """Delete the token or raise ``ConflictError`` (exactly one row must be deleted).

    Call it directly before the change and inside the same transaction (order rule DC-016).
    """
    _check_purpose(purpose, target)
    code = PURPOSE_CONFLICT_CODES[purpose]
    if not isinstance(value, str) or not value:
        raise ConflictError(code)
    with connection.cursor() as cursor:
        cursor.execute(_CONSUME_SQL, [_hash(value), user.pk, purpose, target])
        deleted = cursor.rowcount
    if deleted != 1:
        raise ConflictError(code)
