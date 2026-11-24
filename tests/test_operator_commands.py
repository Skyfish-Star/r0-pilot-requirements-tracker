"""INC-12 tests: the operator commands ``create_first_admin``, ``reset_mfa``, ``rotate_totp_keys``.

API-033, API-034 and API-037 of MOD-011. TC-059 and TC-060 are the planned cases; the other tests
have no TC and check the audit entries, the exit codes, that no secret is printed and that a failed
key rotation changes nothing. They need MariaDB, so they run in CI (CD-01) and are deselected
locally with ``-m "not db"``. A command is run through ``run_from_argv``, as ``manage.py`` does, so
the exit code is the one the operator sees (``CommandError`` is exit 1). Every value is generated.
"""

from __future__ import annotations

import logging
import re
from datetime import timedelta
from typing import Any

import pytest
from cryptography.fernet import Fernet
from django.utils import timezone

import audit as audit_module
from accounts import recovery
from accounts.models import PendingLogin, RecoveryCode, User
from accounts.passwords import verify_password
from accounts_support import (
    FakeBreachService,
    make_user,
    new_client,
    new_password,
    session_for,
    shared_hash,
)
from admin_support import make_admin
from audit.models import AuditLog
from maintenance_support import run_command
from sessions_app.models import Session

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
    pytest.mark.urls("urls_accounts"),
]

PASSWORD_LINE = re.compile(r"Temporary password \(shown once, valid 24 hours\): (\S+)")
LOGIN_LINE = re.compile(r"Login name: (\S+)")


def first_admin(*args: str) -> tuple[int, str, str]:
    return run_command("create_first_admin", *args, app="opsmgmt")


@pytest.mark.tc("TC-059")
def test_the_first_admin_is_created_with_a_temporary_password_shown_once(
    breach: FakeBreachService, caplog: pytest.LogCaptureFixture
) -> None:
    assert User.objects.count() == 0  # a fresh database with no accounts
    with caplog.at_level(logging.DEBUG):
        code, out, err = first_admin()
    assert code == 0 and err == ""
    password = PASSWORD_LINE.search(out)
    login_name = LOGIN_LINE.search(out)
    assert password is not None and login_name is not None
    printed = password.group(1)
    assert len(printed) == 16
    assert (out + err).count(printed) == 1  # printed once
    assert printed not in caplog.text

    admin = User.objects.get()
    assert (admin.role, admin.is_enabled, admin.anonymised) == ("Admin", True, False)
    assert admin.login_name == login_name.group(1)
    assert admin.must_change_password and admin.totp_secret_enc is None
    assert admin.temp_password_expires_at is not None
    lifetime = admin.temp_password_expires_at - timezone.now()
    assert timedelta(hours=23, minutes=58) < lifetime <= timedelta(hours=24)
    assert admin.password is not None and printed not in admin.password  # only a hash is stored
    assert verify_password(printed, admin.password)[0]

    # The Admin logs in with the printed password and is forced to change it, then to enrol TOTP.
    client = new_client()
    login = client.post("/login", {"login_name": admin.login_name, "password": printed})
    assert login.status_code == 302
    forced = client.get("/items/")
    assert (forced.status_code, forced["Location"]) == (302, "/account/password")
    chosen = new_password()
    changed = client.post(
        "/account/password",
        {"current_password": printed, "new_password": chosen, "new_password2": chosen},
    )
    assert changed.status_code == 302
    assert changed["Location"] == "/account/mfa/enrol?notice=pw_changed"
    enrol = client.get("/items/")
    assert (enrol.status_code, enrol["Location"]) == (302, "/account/mfa/enrol")
    assert client.get("/account/mfa/enrol").status_code == 200


@pytest.mark.tc("TC-060")
def test_it_is_refused_while_an_enabled_admin_exists_and_allowed_for_a_disabled_one() -> None:
    enabled = make_admin(prefix="enabled")
    code, out, err = first_admin()
    assert code == 1 and out == ""
    assert "An enabled Admin already exists" in err
    assert list(User.objects.values_list("pk", flat=True)) == [enabled.pk]
    assert AuditLog.objects.count() == 0

    User.objects.filter(pk=enabled.pk).update(is_enabled=False)
    code, out, err = first_admin()
    assert code == 0 and err == ""
    assert User.objects.count() == 2
    created = User.objects.exclude(pk=enabled.pk).get()
    assert (created.role, created.is_enabled) == ("Admin", True)
    # And now an enabled Admin exists again, so a third run is refused.
    assert first_admin("--login-name", "second.one")[0] == 1
    assert User.objects.count() == 2


def test_the_command_writes_one_first_admin_create_entry_by_the_operator() -> None:
    code, out, _ = first_admin("--login-name", "boot.admin", "--display-name", "Boot Admin")
    assert code == 0
    admin = User.objects.get()
    assert (admin.login_name, admin.display_name) == ("boot.admin", "Boot Admin")
    entries = list(AuditLog.objects.all())
    assert len(entries) == 1
    row = entries[0]
    assert (row.action, row.actor_type, row.actor_user_id, row.outcome) == (
        "first_admin_create",
        "operator",
        None,
        "success",
    )
    assert (row.target_type, row.target_id, row.detail) == ("user", admin.pk, None)
    assert PASSWORD_LINE.search(out) is not None


@pytest.mark.parametrize(
    "arguments",
    [
        ["--login-name", "ab"],  # too short
        ["--login-name", "has space"],
        ["--login-name", "x" * 65],
        ["--login-name", "new\nline"],
        ["--display-name", ""],
        ["--display-name", "x" * 101],
        ["--display-name", "bell\x07"],
    ],
)
def test_an_invalid_name_creates_nothing_and_exits_1(arguments: list[str]) -> None:
    code, out, err = first_admin(*arguments)
    assert code == 1 and "Nothing was created" in err
    assert PASSWORD_LINE.search(out) is None
    assert User.objects.count() == 0 and AuditLog.objects.count() == 0


def test_a_login_name_that_is_taken_creates_nothing_and_exits_1() -> None:
    taken = make_user("Reporter", prefix="taken")
    code, _, err = first_admin("--login-name", taken.login_name.upper())
    assert code == 1 and "already in use" in err
    assert User.objects.count() == 1 and AuditLog.objects.count() == 0


def test_the_command_takes_no_password_argument() -> None:
    code, out, _ = first_admin("--password", "chosen-by-the-operator")
    assert code == 2 and PASSWORD_LINE.search(out) is None  # the argument parser refuses it
    assert User.objects.count() == 0


def test_a_failed_audit_insert_creates_no_account(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("audit down")

    monkeypatch.setattr(audit_module, "record", broken)
    with pytest.raises(RuntimeError):
        first_admin()
    assert User.objects.count() == 0


# --- reset_mfa (API-034) --------------------------------------------------------------------


def reset(login: str) -> tuple[int, str, str]:
    return run_command("reset_mfa", login, app="opsmgmt")


def test_reset_mfa_removes_the_authenticator_codes_and_sessions_and_audits_it() -> None:
    admin = make_admin()
    other = make_admin(prefix="other")
    # ck_user_totp: a secret and a pending secret never exist together, so the pending one is on
    # its own account; the replay step needs a secret.
    User.objects.filter(pk=admin.pk).update(last_totp_step=123)
    pending = make_user("Admin", prefix="pend")
    User.objects.filter(pk=pending.pk).update(totp_pending_enc=b"pending")
    recovery.issue(admin)
    recovery.issue(other)
    key = session_for(admin)
    other_key = session_for(other)
    PendingLogin.objects.create(
        token_hash=b"\x01" * 32, user_id=admin.pk, expires_at=timezone.now() + timedelta(minutes=5)
    )

    code, out, err = reset(admin.login_name)
    assert code == 0 and err == ""
    assert reset(pending.login_name)[0] == 0
    pending.refresh_from_db()
    assert pending.totp_pending_enc is None
    assert admin.login_name not in out and str(admin.pk) in out
    admin.refresh_from_db()
    assert (admin.totp_secret_enc, admin.totp_pending_enc, admin.last_totp_step) == (
        None,
        None,
        None,
    )
    assert RecoveryCode.objects.filter(user_id=admin.pk).count() == 0
    assert PendingLogin.objects.filter(user_id=admin.pk).count() == 0
    assert not Session.objects.filter(session_key=key).exists()
    # another account is not touched
    assert Session.objects.filter(session_key=other_key).exists()
    assert RecoveryCode.objects.filter(user_id=other.pk).count() == 10
    other.refresh_from_db()
    assert other.totp_secret_enc is not None
    rows = list(AuditLog.objects.filter(target_id=admin.pk))
    assert len(rows) == 1
    assert (rows[0].action, rows[0].actor_type, rows[0].actor_user_id, rows[0].outcome) == (
        "mfa_reset_operator",
        "operator",
        None,
        "success",
    )
    assert (rows[0].target_type, rows[0].target_id) == ("user", admin.pk)
    # The next login of an Admin without TOTP is forced to enrol (REQ-049).
    assert admin.must_enrol_mfa


def test_reset_mfa_of_an_unknown_account_exits_1_and_changes_nothing() -> None:
    admin = make_admin()
    key = session_for(admin)
    code, out, err = reset("no.such.person")
    assert code == 1 and out == "" and "No account has that login name" in err
    assert "no.such.person" not in err  # the submitted name is not echoed
    assert Session.objects.filter(session_key=key).exists()
    assert AuditLog.objects.count() == 0
    admin.refresh_from_db()
    assert admin.totp_secret_enc is not None


def test_reset_mfa_needs_a_login_name() -> None:
    code, _, _ = run_command("reset_mfa", app="opsmgmt")
    assert code == 2


# --- rotate_totp_keys (API-037) ---------------------------------------------------------------


def rotate() -> tuple[int, str, str]:
    return run_command("rotate_totp_keys", app="opsmgmt")


def stored(user: User) -> tuple[bytes | None, bytes | None]:
    row = User.objects.get(pk=user.pk)
    return (
        None if row.totp_secret_enc is None else bytes(row.totp_secret_enc),
        None if row.totp_pending_enc is None else bytes(row.totp_pending_enc),
    )


def with_tokens(key: str, secret: str | None, pending: str | None = None) -> User:
    assert secret is None or pending is None  # ck_user_totp: never both
    user = make_user("Reporter", prefix="rot")
    User.objects.filter(pk=user.pk).update(
        totp_secret_enc=None if secret is None else Fernet(key).encrypt(secret.encode()),
        totp_pending_enc=None if pending is None else Fernet(key).encrypt(pending.encode()),
    )
    return user


def test_rotation_re_encrypts_every_secret_and_pending_secret_under_the_new_key(
    settings: Any,
) -> None:
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    settings.TRACKER_ENCRYPTION_KEYS = (new, old)
    one = with_tokens(old, "PLAINONE")
    two = with_tokens(old, "PLAINTWO")
    two_pending = with_tokens(old, None, "PENDINGTWO")
    three = with_tokens(old, None, "PENDINGTHREE")
    done = with_tokens(new, "ALREADYNEW")
    none = with_tokens(old, None, None)
    before_done = stored(done)

    code, out, err = rotate()
    assert code == 0 and err == ""
    for plain in ("PLAINONE", "PLAINTWO", "PENDINGTWO", "PENDINGTHREE", "ALREADYNEW"):
        assert plain not in out
    assert "Re-encrypted 4 secrets" in out and "1 already used it" in out

    primary = Fernet(new)
    assert primary.decrypt(stored(one)[0] or b"") == b"PLAINONE"
    assert primary.decrypt(stored(two)[0] or b"") == b"PLAINTWO"
    assert primary.decrypt(stored(two_pending)[1] or b"") == b"PENDINGTWO"
    assert stored(three)[0] is None and primary.decrypt(stored(three)[1] or b"") == b"PENDINGTHREE"
    assert stored(done) == before_done  # already under the new key: not rewritten
    assert stored(none) == (None, None)

    rows = list(AuditLog.objects.all())
    assert len(rows) == 1
    assert (rows[0].action, rows[0].actor_type, rows[0].actor_user_id, rows[0].outcome) == (
        "totp_key_rotate",
        "operator",
        None,
        "success",
    )
    assert (rows[0].target_type, rows[0].target_id, rows[0].detail) == (None, None, None)

    # A second run has nothing left to change: the previous key can be removed.
    code, out, _ = rotate()
    assert code == 0 and "Re-encrypted 0 secrets" in out and "5 already used it" in out


def test_a_secret_no_key_opens_stops_the_rotation_before_anything_is_written(
    settings: Any,
) -> None:
    old, new, lost = (Fernet.generate_key().decode() for _ in range(3))
    settings.TRACKER_ENCRYPTION_KEYS = (new, old)
    fine = with_tokens(old, "PLAINONE")
    broken = with_tokens(lost, "PLAINTWO")
    broken_pending = with_tokens(lost, None, "PENDINGTWO")
    before = (stored(fine), stored(broken), stored(broken_pending))

    code, out, err = rotate()
    assert code == 1 and out == ""
    assert "cannot be opened" in err and str(broken.pk) in err
    assert "PLAIN" not in err and old not in err and new not in err and lost not in err
    assert (stored(fine), stored(broken), stored(broken_pending)) == before
    assert Fernet(old).decrypt(stored(fine)[0] or b"") == b"PLAINONE"  # still readable
    assert AuditLog.objects.count() == 0


def test_a_failure_after_the_writes_rolls_every_secret_back(
    settings: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    settings.TRACKER_ENCRYPTION_KEYS = (new, old)
    users = [
        with_tokens(old, f"PLAIN{n}") if n % 2 == 0 else with_tokens(old, None, f"PENDING{n}")
        for n in range(4)
    ]
    before = [stored(user) for user in users]

    def broken(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("audit down")

    monkeypatch.setattr(audit_module, "record", broken)
    with pytest.raises(RuntimeError):
        rotate()
    assert [stored(user) for user in users] == before  # no mixed keys, nothing lost
    for number, user in enumerate(users):
        column = 0 if number % 2 == 0 else 1
        plain = f"PLAIN{number}" if column == 0 else f"PENDING{number}"
        assert Fernet(old).decrypt(stored(user)[column] or b"") == plain.encode()
    assert AuditLog.objects.count() == 0


def test_rotation_with_no_key_configured_changes_nothing(settings: Any) -> None:
    settings.TRACKER_ENCRYPTION_KEYS = ()
    code, _, err = rotate()
    assert code == 1 and "No encryption key" in err


def test_an_account_without_a_secret_is_not_touched(settings: Any) -> None:
    """The row of an account that holds no TOTP secret is neither locked nor rewritten."""
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    settings.TRACKER_ENCRYPTION_KEYS = (new, old)
    plain = make_user("Reporter", prefix="plain")
    with_tokens(old, "PLAINONE")
    assert rotate()[0] == 0
    plain.refresh_from_db()
    assert plain.password == shared_hash() and plain.totp_secret_enc is None
