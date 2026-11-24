"""Server-side session store on ``tracker_ops.session`` (MOD-003, DAT-008, ADR-003).

Django's own database backend is not used because its ``save()`` writes every column of the row,
which would overwrite the request counter (DC-019), and because it needs ``contrib.sessions``.
``SessionStore.save()`` writes ``session_data``, ``expire_date`` and ``user_id`` only and never
``rate_minute`` or ``rate_count``.

Payload keys written by this module: ``uid`` (internal user ID, after login) and ``login_at``
(epoch seconds of the login, read by ``AbsoluteTimeoutMiddleware``).
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.contrib.sessions.backends.base import CreateError, SessionBase
from django.core.exceptions import SuspiciousOperation
from django.db import IntegrityError, transaction
from django.utils import timezone

from sessions_app.models import Session

logger = logging.getLogger("tracker.sessions")

# Sessions of the login page, before any user is attached, live 15 minutes (SD-04).
ANONYMOUS_SESSION_SECONDS = 900


class SessionStore(SessionBase):
    """Session store whose row has the extra columns of DAT-008."""

    def get_expiry_age(self, **kwargs: Any) -> int:
        """30 minutes idle (sliding) for a signed-in session, 15 minutes before login."""
        if self.get("uid") is None:
            return ANONYMOUS_SESSION_SECONDS
        return int(settings.SESSION_COOKIE_AGE)

    def get_expiry_date(self, **kwargs: Any) -> Any:
        return timezone.now() + timedelta(seconds=self.get_expiry_age())

    def _user_id(self, data: dict[str, Any]) -> int | None:
        uid = data.get("uid")
        return uid if isinstance(uid, int) and not isinstance(uid, bool) else None

    def exists(self, session_key: str) -> bool:
        return bool(Session.objects.filter(session_key=session_key).exists())

    def load(self) -> dict[str, Any]:
        if self.session_key is None:
            return {}
        try:
            row = Session.objects.get(session_key=self.session_key, expire_date__gt=timezone.now())
            data: dict[str, Any] = self.decode(row.session_data)
            return data
        except Session.DoesNotExist:
            pass
        except SuspiciousOperation:
            logger.warning("session payload refused")
        self._session_key = None
        return {}

    def create(self) -> None:
        while True:
            self._session_key = self._get_new_session_key()
            try:
                self.save(must_create=True)
            except CreateError:
                continue
            self.modified = True
            return

    def save(self, must_create: bool = False) -> None:
        if self.session_key is None:
            return self.create()
        data = self._get_session(no_load=must_create)
        payload = self.encode(data)
        expire = self.get_expiry_date()
        user_id = self._user_id(data)
        if must_create:
            try:
                with transaction.atomic():
                    Session.objects.create(
                        session_key=self.session_key,
                        session_data=payload,
                        expire_date=expire,
                        user_id=user_id,
                        created_at=timezone.now(),
                    )
            except IntegrityError as error:
                raise CreateError from error
        else:
            # Three columns only: the counter columns belong to RateLimitMiddleware.
            updated = Session.objects.filter(session_key=self.session_key).update(
                session_data=payload, expire_date=expire, user_id=user_id
            )
            if updated == 0:
                # The row was deleted while the request ran (another request revoked this
                # session, CD-08). The session is already ended: skip the save, never re-create
                # the row, so the revocation holds and the request keeps its own answer.
                logger.info("session ended during the request, save skipped")
        return None

    def delete(self, session_key: str | None = None) -> None:
        key = session_key if session_key is not None else self.session_key
        if key is None:
            return
        Session.objects.filter(session_key=key).delete()

    @classmethod
    def clear_expired(cls) -> None:
        Session.objects.filter(expire_date__lt=timezone.now()).delete()
