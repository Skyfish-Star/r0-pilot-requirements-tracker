"""Account and login-throttle models (MOD-004, DAT-001, DAT-010, DAT-011).

The tables are created by reviewed ``RunSQL`` in the migrations (collations, ``REGEXP`` checks and
``ON UPDATE`` that Django cannot express). These models describe the columns for the ORM and
must stay equal to the migration state, which ``makemigrations --check`` verifies.

``User`` derives from ``AbstractBaseUser`` only: no ``PermissionsMixin``, so there are no
permission tables, and ``last_login`` is removed, so no last-login date or address is stored
(SEC-059). Rights come from ``policy.can``, never from Django permissions.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.db import models
from django.db.models.functions import Now


class User(AbstractBaseUser):
    """An account (DAT-001). ``password`` holds the Argon2id encoded hash (column password_hash)."""

    id = models.AutoField(primary_key=True)
    login_name = models.CharField(max_length=64, unique=True)
    display_name = models.CharField(max_length=100)
    role = models.CharField(max_length=10)
    is_enabled = models.BooleanField(default=True)
    must_change_password = models.BooleanField(default=True)
    temp_password_expires_at = models.DateTimeField(null=True)
    password = models.CharField(max_length=255, null=True, db_column="password_hash")  # noqa: DJ001
    failed_login_count = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True)
    totp_secret_enc = models.BinaryField(max_length=255, null=True)
    totp_pending_enc = models.BinaryField(max_length=255, null=True)
    last_totp_step = models.PositiveBigIntegerField(null=True)
    anonymised = models.BooleanField(default=False)
    created_at = models.DateTimeField(db_default=Now())
    # Maintained by the database (ON UPDATE CURRENT_TIMESTAMP(6), DC-020). Never ``auto_now``
    # (QuerySet.update() would skip it) and never written by code: always save(update_fields=...).
    updated_at = models.DateTimeField(db_default=Now(), editable=False)

    last_login = None  # SEC-059: no stored last-login time

    USERNAME_FIELD = "login_name"
    REQUIRED_FIELDS: list[str] = []

    class Meta:
        db_table = "user_account"

    def __str__(self) -> str:
        return f"account {self.pk}"  # never the login name

    @property
    def is_active(self) -> bool:
        return bool(self.is_enabled and not self.anonymised)

    @property
    def has_totp(self) -> bool:
        return self.totp_secret_enc is not None

    @property
    def must_enrol_mfa(self) -> bool:
        """True for an Admin without a confirmed TOTP secret (REQ-049, SEC-007)."""
        return bool(self.role == "Admin" and self.totp_secret_enc is None)


class RecoveryCode(models.Model):
    """One of the 10 recovery codes of an account (DAT-002): only the keyed HMAC is stored."""

    id = models.BigAutoField(primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, db_column="user_id")
    code_hmac = models.BinaryField(max_length=32)
    used_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        db_table = "recovery_code"

    def __str__(self) -> str:
        return "recovery code"  # never the HMAC


class PendingLogin(models.Model):
    """The 5-minute record between the password step and the code step (DAT-009).

    It grants no privileges. Only the SHA-256 of the random token in the pending cookie is stored.
    """

    token_hash = models.BinaryField(max_length=32, primary_key=True)
    user_id = models.PositiveIntegerField()
    created_at = models.DateTimeField(db_default=Now())
    expires_at = models.DateTimeField()

    class Meta:
        db_table = "`tracker_ops`.`pending_login`"

    def __str__(self) -> str:
        return "pending login"  # never the hash


class LoginFailure(models.Model):
    """One wrong password, wrong TOTP code or wrong recovery code (DAT-010, SEC-005, SEC-070).

    The submitted login name is never stored (SEC-047).
    """

    id = models.BigAutoField(primary_key=True)
    address = models.BinaryField(max_length=16)
    user_id = models.PositiveIntegerField(null=True)
    failed_at = models.DateTimeField(db_default=Now())

    class Meta:
        db_table = "`tracker_ops`.`login_failure`"

    def __str__(self) -> str:
        return "login failure"  # never the address


class LoginThrottle(models.Model):
    """A blocked client address (DAT-011): carries the 15-minute block of SEC-005."""

    address = models.BinaryField(max_length=16, primary_key=True)
    blocked_until = models.DateTimeField()
    audit_logged_at = models.DateTimeField(null=True)

    class Meta:
        db_table = "`tracker_ops`.`login_throttle`"

    def __str__(self) -> str:
        return "login throttle"  # never the address


class AnonymousUser:
    """The ``request.user`` of a request without a valid session. Holds no rights."""

    pk: int | None = None
    id: int | None = None
    role: str | None = None
    is_authenticated = False
    is_enabled = False
    must_change_password = False
    must_enrol_mfa = False
    display_name = ""

    def __str__(self) -> str:
        return "anonymous"

    def __eq__(self, other: Any) -> bool:
        return isinstance(other, AnonymousUser)

    def __hash__(self) -> int:
        return 1
