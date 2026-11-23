"""Session helpers called by the account views (MOD-003): start, revoke (SEC-018, SEC-020/021)."""

from __future__ import annotations

import time
from typing import Any

from django.http import HttpRequest
from django.middleware.csrf import rotate_token

from sessions_app.models import Session


def begin_session(request: HttpRequest, user: Any) -> None:
    """Attach ``user`` to the request's session under a new key (SEC-018).

    Call it after the password step (no MFA) or the code step (MFA), never before. The key is
    cycled so a key known before login is worthless, and the CSRF secret is rotated.
    """
    session = request.session
    session.cycle_key()
    session["uid"] = int(user.pk)
    session["login_at"] = int(time.time())
    rotate_token(request)


def revoke_all(user: Any) -> int:
    """Delete every session row of ``user`` (password change or reset, disable, MFA reset)."""
    deleted, _ = Session.objects.filter(user_id=user.pk).delete()
    return int(deleted)


def revoke_others(user: Any, session_key: str) -> int:
    """Delete every session row of ``user`` except ``session_key`` (API-008)."""
    deleted, _ = Session.objects.filter(user_id=user.pk).exclude(session_key=session_key).delete()
    return int(deleted)
