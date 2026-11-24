"""The pending-login record between the password step and the code step (MOD-004, DAT-009).

After a right password for an account with TOTP, no session is opened. A random token goes into
a short-lived cookie and only its SHA-256 into ``tracker_ops.pending_login`` with a 5-minute
expiry. The record grants no privileges: nothing but ``/login/code`` reads it. A later wrong code
leaves the record in place (the user may retry until the lockout); a right code deletes it.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Final

from django.http import HttpRequest, HttpResponse

from accounts.models import PendingLogin

COOKIE_NAME: Final = "__Host-pendinglogin"
LIFETIME: Final = timedelta(minutes=5)
_TOKEN_MAX_LENGTH: Final = 100


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


def create(user_id: int, now: datetime) -> str:
    """Store a new record for ``user_id`` and return the token for the cookie."""
    token = secrets.token_urlsafe(32)
    PendingLogin.objects.create(
        token_hash=_digest(token), user_id=user_id, created_at=now, expires_at=now + LIFETIME
    )
    return token


def find(request: HttpRequest) -> PendingLogin | None:
    """The record of the request's pending cookie, expired or not; None without a valid one."""
    token = request.COOKIES.get(COOKIE_NAME, "")
    if not token or len(token) > _TOKEN_MAX_LENGTH:
        return None
    found: PendingLogin | None = PendingLogin.objects.filter(token_hash=_digest(token)).first()
    return found


def delete(record: PendingLogin) -> None:
    PendingLogin.objects.filter(token_hash=record.token_hash).delete()


def set_cookie(response: HttpResponse, token: str) -> None:
    """Short-lived cookie for the five minutes: Secure, HttpOnly, SameSite=Strict, host-only."""
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=int(LIFETIME.total_seconds()),
        path="/",
        secure=True,
        httponly=True,
        samesite="Strict",
    )


def clear_cookie(response: HttpResponse) -> None:
    response.delete_cookie(COOKIE_NAME, path="/", samesite="Strict")
