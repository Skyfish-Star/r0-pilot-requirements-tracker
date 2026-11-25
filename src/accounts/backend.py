"""The authentication backend (MOD-004, ADR-002, SEC-004, SEC-006, SEC-015, SEC-075).

Every attempt runs exactly one Argon2id verification, against the account's hash when the account
can log in and against a fixed dummy hash otherwise (unknown, locked, disabled, anonymised, or a
temporary password past its 24 hours or already used), so all cases take the same work and the
caller shows the same message. A busy hash slot raises ``SlotsBusy`` before any counter changes.

A temporary password is single-use (SEC-013, ADR-002, SR-001): the first successful sign-in with it
sets its expiry to that moment, so it cannot sign in again. The claim is a compare-and-set on the
flag and the expiry that were read (SR-008), so two sign-ins at the same time cannot both win; the
loser is a failed attempt. The session that signed in stays valid
and can finish the forced change (the change page checks the current password itself, API-006).

Lockout (SEC-004): the fifth consecutive failure locks the account for 15 minutes; a success
resets the counter. A locked account is not locked again or extended by further attempts, so
nobody can keep an account locked by sending wrong passwords. For an account with TOTP the reset
waits for the code step (INC-04), so a known password does not clear the counter that guards the
code.

Refusal events (``login_failure``, ``account_lock``, ``throttle``) are written by
``audit.record_after_refusal`` (separate connection) so they survive a rollback.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Final

from django.db.models import F
from django.http import HttpRequest
from django.utils import timezone

import audit
from accounts import throttle
from accounts.models import User
from accounts.passwords import verify_password

LOCKOUT_FAILURES: Final = 5
LOCKOUT_DURATION: Final = timedelta(minutes=15)


def _is_locked(user: User, now: datetime) -> bool:
    return user.locked_until is not None and user.locked_until > now


def _temporary_password_expired(user: User, now: datetime) -> bool:
    return (
        user.must_change_password
        and user.temp_password_expires_at is not None
        and now >= user.temp_password_expires_at
    )


def can_attempt(user: User | None, now: datetime) -> bool:
    """True when the password of ``user`` may be checked for real (else the dummy is used)."""
    return (
        user is not None
        and user.is_enabled
        and not user.anonymised
        and user.password is not None
        and not _is_locked(user, now)
        and not _temporary_password_expired(user, now)
    )


class TrackerBackend:
    def authenticate(
        self,
        request: HttpRequest | None,
        login_name: str | None = None,
        password: str | None = None,
        **kwargs: Any,
    ) -> User | None:
        """Return the account when the password is right, else None (and count the failure)."""
        if request is None or login_name is None or password is None:
            return None
        now = timezone.now()
        user: User | None = User.objects.filter(login_name=login_name.strip()).first()
        attempt = can_attempt(user, now)
        ok, upgraded = verify_password(password, user.password if attempt and user else None)
        if attempt and ok and user is not None and self._succeeded(user, upgraded):
            return user
        self._failed(request, user, now)
        return None

    def get_user(self, user_id: int) -> User | None:
        found: User | None = User.objects.filter(
            pk=user_id, is_enabled=True, anonymised=False
        ).first()
        return found

    @staticmethod
    def claim_temporary_password(user: User) -> bool:
        """Use up a temporary password once (SEC-013, SR-001, SR-008): a compare-and-set.

        ``user`` was read before the slow hash check. The row is changed only if it still has the
        flag and the expiry that were read, so of two sign-ins that run at the same time only one
        changes a row and gets True; the other gets False and is a failed attempt. The value is
        set to the moment of use (ck_user_temp_expiry allows it while the flag is set).
        """
        expires = user.temp_password_expires_at
        rows = User.objects.filter(pk=user.pk, must_change_password=True)
        if expires is None:
            rows = rows.filter(temp_password_expires_at__isnull=True)
        else:
            rows = rows.filter(temp_password_expires_at=expires)
        claimed: int = rows.update(temp_password_expires_at=timezone.now())
        return claimed == 1

    @staticmethod
    def _succeeded(user: User, upgraded_hash: str | None) -> bool:
        """Record a right password; False when the temporary password was claimed meanwhile."""
        if user.must_change_password and not TrackerBackend.claim_temporary_password(user):
            return False
        changes: dict[str, Any] = {}
        if upgraded_hash is not None:
            changes["password"] = upgraded_hash
        # With TOTP the counter is cleared after the code step, not here (see module docstring).
        if not user.has_totp and (user.failed_login_count or user.locked_until is not None):
            changes.update(failed_login_count=0, locked_until=None)
        if changes:
            User.objects.filter(pk=user.pk).update(**changes)
        return True

    @staticmethod
    def register_failure(request: HttpRequest, user: User, now: datetime) -> None:
        """Count a wrong password outside the login form (API-006, CD-05) like a failed login."""
        TrackerBackend._failed(request, user, now)

    @staticmethod
    def _failed(request: HttpRequest, user: User | None, now: datetime) -> None:
        address = throttle.request_address(request)
        target = ("user", int(user.pk)) if user is not None else None
        audit.record_after_refusal(
            "login_failure", audit.ADDRESS, target, "refused", address=address
        )
        if throttle.record_failure(address, int(user.pk) if user is not None else None, now):
            audit.record_after_refusal("throttle", audit.ADDRESS, None, "refused", address=address)
        if user is not None and user.is_enabled and not user.anonymised:
            TrackerBackend._count_against_account(user, now)

    @staticmethod
    def _count_against_account(user: User, now: datetime) -> None:
        if _is_locked(user, now):
            return  # already locked: never extended (a counted failure would lengthen it)
        if user.locked_until is not None:  # the lock ran out: start a fresh run of failures
            User.objects.filter(pk=user.pk).update(failed_login_count=0, locked_until=None)
        User.objects.filter(pk=user.pk).update(failed_login_count=F("failed_login_count") + 1)
        count = User.objects.values_list("failed_login_count", flat=True).get(pk=user.pk)
        if count >= LOCKOUT_FAILURES:
            locked = User.objects.filter(pk=user.pk, locked_until__isnull=True).update(
                locked_until=now + LOCKOUT_DURATION
            )
            if locked:
                audit.record_after_refusal(
                    "account_lock", audit.SYSTEM, ("user", int(user.pk)), "refused"
                )
