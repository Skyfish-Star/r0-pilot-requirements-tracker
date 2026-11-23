"""Absolute session timeout and per-session request counter (MOD-003, SEC-017, SEC-045).

Both run after ``SessionMiddleware`` and outside the view's transaction, so the counter write is
autocommitted at once (DC-019).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Final

from django.db import connection
from django.http import HttpRequest, HttpResponse

from tracker.errors import handler429

logger = logging.getLogger("tracker.sessions")

ABSOLUTE_LIFETIME_SECONDS: Final = 12 * 3600
REQUESTS_PER_MINUTE: Final = 300

# rate_count is listed before rate_minute so that the IF compares with the old bucket: MariaDB
# evaluates the SET items from left to right. One statement, so concurrent requests all count.
# LEAST(..., 65535) keeps a flood inside SMALLINT UNSIGNED so strict mode raises no overflow.
_RATE_UPDATE_SQL: Final = (
    "UPDATE `tracker_ops`.`session` "
    "SET rate_count = IF(rate_minute = %s, LEAST(rate_count + 1, 65535), 1), "
    "rate_minute = %s WHERE session_key = %s"
)
_RATE_SELECT_SQL: Final = "SELECT rate_count FROM `tracker_ops`.`session` WHERE session_key = %s"


def _now() -> float:
    return time.time()


class AbsoluteTimeoutMiddleware:
    """End a signed-in session 12 hours after the login, however active it is (SEC-017)."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        session = request.session
        if session.session_key is not None and session.get("uid") is not None:
            login_at = session.get("login_at")
            valid = isinstance(login_at, int | float) and not isinstance(login_at, bool)
            if not valid or _now() - float(login_at) > ABSOLUTE_LIFETIME_SECONDS:
                session.flush()
        return self.get_response(request)


class RateLimitMiddleware:
    """300 requests a minute per session, answered 429 with ``Retry-After`` (SEC-045)."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        key = request.session.session_key
        if key is not None and self._count(key) > REQUESTS_PER_MINUTE:
            return handler429(request)
        return self.get_response(request)

    @staticmethod
    def _count(session_key: str) -> int:
        minute = int(_now() // 60)
        with connection.cursor() as cursor:
            cursor.execute(_RATE_UPDATE_SQL, [minute, minute, session_key])
            cursor.execute(_RATE_SELECT_SQL, [session_key])
            row = cursor.fetchone()
        return int(row[0]) if row is not None else 0
