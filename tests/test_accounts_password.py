"""INC-03 tests: change password (API-006) and its message rules.

TC-008, TC-038 and TC-275 are the planned cases; the other tests have no TC. They need MariaDB, so
they run in CI (CD-01) and are deselected locally with ``-m "not db"``. The breached-password
service is a fake connection (``breach`` fixture); no test reaches the real service. Every value
is generated.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from django.utils import timezone

from accounts.models import LoginFailure, LoginThrottle, User
from accounts_support import (
    FakeBreachService,
    make_user,
    new_client,
    new_password,
    notice_area,
    session_for,
    sha1_upper,
    shared_password,
    signed_in_client,
    text,
)
from audit.models import AuditLog
from sessions_app.models import Session

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
    pytest.mark.urls("urls_accounts"),
]

PATH = "/account/password"


def change(client: Any, current: str, new: str, repeat: str | None = None) -> Any:
    return client.post(
        PATH,
        {
            "current_password": current,
            "new_password": new,
            "new_password2": new if repeat is None else repeat,
        },
    )


def can_log_in(user: User, password: str) -> bool:
    response = new_client().post("/login", {"login_name": user.login_name, "password": password})
    return bool(response.status_code == 302)


@pytest.mark.tc("TC-008")
def test_password_check_down_refuses_the_change_and_keeps_the_old_password(
    breach: FakeBreachService,
) -> None:
    breach.error = TimeoutError("timed out after 3 s")
    user = make_user("Reporter", prefix="rep")
    before = user.password
    client = signed_in_client(user)
    response = change(client, shared_password(), new_password())
    assert response.status_code == 200
    assert text("msg.pw_check_down") in response.content.decode()
    assert text("msg.pw_check_down") == "The password check is unavailable, try again later"
    user.refresh_from_db()
    assert user.password == before
    assert can_log_in(user, shared_password())
    assert len(breach.requests) == 1
    assert breach.requests[0][3] == 3  # the 3 second timeout of ADR-012


@pytest.mark.tc("TC-038")
def test_change_needs_the_current_password_and_changes_the_login(
    breach: FakeBreachService,
) -> None:
    user = make_user("Reporter", prefix="rep")
    old_hash = user.password
    client = signed_in_client(user)
    chosen = new_password()

    response = change(client, shared_password(), chosen)
    assert response.status_code == 302
    page = client.get(response["Location"])
    assert text("msg.pw_changed") in page.content.decode()
    user.refresh_from_db()
    assert user.password != old_hash
    assert not can_log_in(user, shared_password())
    assert can_log_in(user, chosen)

    stored = user.password
    wrong = change(client, shared_password(), new_password())
    assert wrong.status_code == 200
    assert text("msg.pw_current_wrong") in wrong.content.decode()
    user.refresh_from_db()
    assert user.password == stored


@pytest.mark.tc("TC-275")
def test_change_redirects_with_the_notice_that_shows_once(breach: FakeBreachService) -> None:
    user = make_user("Reporter", prefix="rep")
    client = signed_in_client(user)
    response = change(client, shared_password(), new_password())
    assert response.status_code == 302
    assert response["Location"] == "/?notice=pw_changed"
    body = client.get(response["Location"]).content.decode()
    assert body.count(text("msg.pw_changed")) == 1
    assert text("msg.pw_changed") in notice_area(body)


@pytest.mark.tc("TC-040")
def test_change_ends_other_sessions_cycles_the_key_and_audits(breach: FakeBreachService) -> None:
    user = make_user()
    other_account = make_user()
    key_here, key_there = session_for(user), session_for(user)
    key_unrelated = session_for(other_account)
    client = signed_in_client(user, key=key_here)
    assert change(client, shared_password(), new_password()).status_code == 302
    assert not Session.objects.filter(session_key=key_there).exists()
    assert Session.objects.filter(session_key=key_unrelated).exists()
    assert not Session.objects.filter(session_key=key_here).exists()  # the key was cycled
    key_now = client.cookies["__Host-sessionid"].value
    assert Session.objects.get(session_key=key_now).user_id == user.pk
    assert client.get("/").status_code == 200
    assert AuditLog.objects.filter(action="password_change", actor_user_id=user.pk).count() == 1


def test_temporary_password_change_clears_the_flag_and_the_expiry(
    breach: FakeBreachService,
) -> None:
    user = make_user(
        must_change_password=True, temp_password_expires_at=timezone.now() + timedelta(hours=5)
    )
    client = signed_in_client(user)
    page = client.get(PATH)
    assert text("msg.must_change") in page.content.decode()
    chosen = new_password()
    assert change(client, shared_password(), chosen).status_code == 302
    user.refresh_from_db()
    assert (user.must_change_password, user.temp_password_expires_at) == (False, None)
    assert client.get("/").status_code == 200  # the forced state is over


@pytest.mark.tc("TC-036")
def test_a_temporary_password_signs_in_once_and_the_session_can_still_finish_the_change(
    breach: FakeBreachService,
) -> None:
    """SR-001, SEC-013, ADR-002: cleared on first use; the signed-in session is not cut off."""
    user = make_user(
        must_change_password=True, temp_password_expires_at=timezone.now() + timedelta(hours=5)
    )
    first = new_client()
    signed = first.post("/login", {"login_name": user.login_name, "password": shared_password()})
    assert signed.status_code == 302
    # The change is not done: log out, and the same temporary password is refused.
    again = new_client().post(
        "/login", {"login_name": user.login_name, "password": shared_password()}
    )
    assert again.status_code == 200
    assert text("msg.login_failed") in again.content.decode()
    user.refresh_from_db()
    assert user.must_change_password is True  # the account still has to change its password
    # The session that signed in with it can still finish the forced change.
    chosen = new_password()
    assert first.get(PATH).status_code == 200
    assert change(first, shared_password(), chosen).status_code == 302
    user.refresh_from_db()
    assert (user.must_change_password, user.temp_password_expires_at) == (False, None)
    assert can_log_in(user, chosen)
    assert not can_log_in(user, shared_password())


def test_a_second_claim_of_the_same_temporary_password_is_refused_and_counted(
    breach: FakeBreachService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SR-008: another sign-in claims the row between this one's read and its update.

    The race is made by hand, without timing: the password check is wrapped so that the other
    sign-in's claim is written after this attempt has read the row and before it updates it.
    """
    from accounts import backend

    user = make_user(
        must_change_password=True, temp_password_expires_at=timezone.now() + timedelta(hours=5)
    )
    real = backend.verify_password

    def verify_then_lose_the_race(password: str, stored: Any) -> Any:
        result = real(password, stored)
        User.objects.filter(pk=user.pk).update(temp_password_expires_at=timezone.now())
        return result

    monkeypatch.setattr(backend, "verify_password", verify_then_lose_the_race)
    client = new_client()
    refused = client.post("/login", {"login_name": user.login_name, "password": shared_password()})
    assert refused.status_code == 200
    assert text("msg.login_failed") in refused.content.decode()
    assert not Session.objects.filter(user_id=user.pk).exists()  # no session was created
    user.refresh_from_db()
    assert user.failed_login_count == 1  # counted like any other failure
    assert AuditLog.objects.filter(action="login_failure").count() == 1


def test_an_admin_without_totp_is_sent_to_enrolment_with_the_notice(
    breach: FakeBreachService,
) -> None:
    admin = make_user("Admin", prefix="adm", must_change_password=True, totp=False)
    client = signed_in_client(admin)
    response = change(client, shared_password(), new_password())
    assert response["Location"] == "/account/mfa/enrol?notice=pw_changed"
    body = client.get(response["Location"]).content.decode()
    assert text("msg.pw_changed") in notice_area(body)


@pytest.mark.tc("TC-006")
@pytest.mark.parametrize("length", [11, 129])
def test_a_password_outside_12_to_128_characters_is_refused(
    length: int, breach: FakeBreachService
) -> None:
    user = make_user()
    before = user.password
    response = change(signed_in_client(user), shared_password(), "a" * length)
    assert response.status_code == 200
    assert text("msg.pw_length") in response.content.decode()
    user.refresh_from_db()
    assert user.password == before


@pytest.mark.tc("TC-006")
@pytest.mark.parametrize("length", [12, 64, 128])
def test_a_password_of_12_64_and_128_characters_is_accepted(
    length: int, breach: FakeBreachService
) -> None:
    user = make_user()
    chosen = "b" * length
    assert change(signed_in_client(user), shared_password(), chosen).status_code == 302
    user.refresh_from_db()
    assert can_log_in(user, chosen)


def test_mismatch_and_missing_fields_are_refused_without_a_change(
    breach: FakeBreachService,
) -> None:
    user = make_user()
    before = user.password
    client = signed_in_client(user)
    mismatch = change(client, shared_password(), new_password(), repeat=new_password())
    assert text("msg.pw_mismatch") in mismatch.content.decode()
    empty = client.post(PATH, {})
    assert empty.status_code == 200
    user.refresh_from_db()
    assert user.password == before
    assert breach.requests == []  # nothing is sent to the service for a rejected form


def test_a_breached_password_is_refused_and_only_a_prefix_is_sent(
    breach: FakeBreachService,
) -> None:
    chosen = new_password()
    digest = sha1_upper(chosen)
    breach.body = (
        f"0018A45C4D1DEF81644B54AB7F969B88D65:0\r\n{digest[5:]}:42\r\n"
        "00D4F6E8FA6EECAD2A3AA415EEC418D38EC:2\r\n"
    )
    user = make_user()
    before = user.password
    response = change(signed_in_client(user), shared_password(), chosen)
    assert response.status_code == 200
    assert text("msg.pw_breached") in response.content.decode()
    user.refresh_from_db()
    assert user.password == before
    host, path, headers, timeout = breach.requests[0]
    assert (host, path) == ("api.pwnedpasswords.com", f"/range/{digest[:5]}")
    assert headers["Add-Padding"] == "true"
    assert digest[5:] not in path and chosen not in path
    assert timeout == 3


def test_a_padded_entry_with_count_zero_is_not_a_hit(breach: FakeBreachService) -> None:
    chosen = new_password()
    digest = sha1_upper(chosen)
    breach.body = f"{digest[5:]}:0\r\n"
    user = make_user()
    assert change(signed_in_client(user), shared_password(), chosen).status_code == 302


def test_a_service_error_status_fails_closed(breach: FakeBreachService) -> None:
    breach.status = 503
    user = make_user()
    response = change(signed_in_client(user), shared_password(), new_password())
    assert text("msg.pw_check_down") in response.content.decode()


def test_an_unauthenticated_request_is_sent_to_login_and_a_get_changes_nothing() -> None:
    assert new_client().get(PATH).status_code == 302
    user = make_user()
    before = user.password
    assert signed_in_client(user).get(PATH).status_code == 200
    user.refresh_from_db()
    assert user.password == before
    assert AuditLog.objects.count() == 0


def test_busy_hash_slots_answer_429_on_a_password_change(
    settings: Any, tmp_path: Any, breach: FakeBreachService
) -> None:
    from accounts.slots import hash_slot

    settings.TRACKER_SLOT_DIR = str(tmp_path)
    user = make_user()
    client = signed_in_client(user)
    with hash_slot(), hash_slot():
        response = change(client, shared_password(), new_password())
    assert response.status_code == 429
    assert text("msg.too_many") in response.content.decode()
    user.refresh_from_db()
    assert can_log_in(user, shared_password())


def test_four_wrong_current_passwords_then_the_right_one_changes_and_resets(
    breach: FakeBreachService,
) -> None:
    user = make_user()
    client = signed_in_client(user)
    for _ in range(4):
        response = change(client, "wrong-" + shared_password(), new_password())
        assert text("msg.pw_current_wrong") in response.content.decode()
    user.refresh_from_db()
    assert user.failed_login_count == 4
    assert change(client, shared_password(), new_password()).status_code == 302
    user.refresh_from_db()
    assert (user.failed_login_count, user.locked_until) == (0, None)


def test_five_wrong_current_passwords_lock_the_account_and_refuse_without_hashing(
    breach: FakeBreachService, monkeypatch: pytest.MonkeyPatch
) -> None:
    from accounts import views

    user = make_user()
    client = signed_in_client(user)
    for _ in range(5):
        change(client, "wrong-" + shared_password(), new_password())
    user.refresh_from_db()
    assert user.locked_until is not None
    assert AuditLog.objects.filter(action="account_lock", target_id=user.pk).count() == 1
    assert AuditLog.objects.filter(action="login_failure", target_id=user.pk).count() == 5

    def never(*args: Any) -> Any:
        raise AssertionError("the password must not be verified while locked")

    monkeypatch.setattr(views, "verify_password", never)
    refused = change(client, shared_password(), new_password())
    assert refused.status_code == 429
    assert text("msg.too_many") in refused.content.decode()
    monkeypatch.undo()
    assert not can_log_in(user, shared_password())  # a correct login is refused generically


def test_wrong_current_passwords_feed_the_address_throttle(breach: FakeBreachService) -> None:
    users = [make_user() for _ in range(10)]
    for user in users:
        change(signed_in_client(user), "wrong-" + shared_password(), new_password())
    assert LoginFailure.objects.count() == 10
    assert LoginThrottle.objects.count() == 1
    other = make_user()
    refused = change(signed_in_client(other), shared_password(), new_password())
    assert refused.status_code == 429
    other.refresh_from_db()
    assert other.failed_login_count == 0


def test_a_password_post_without_a_csrf_token_is_refused_and_changes_nothing() -> None:
    """Proof of the CSRF control behind the nosemgrep marker on the password form."""
    user = make_user()
    before = user.password
    client = signed_in_client(user, enforce_csrf_checks=True)
    response = change(client, shared_password(), new_password())
    assert response.status_code == 403
    user.refresh_from_db()
    assert user.password == before
    assert AuditLog.objects.count() == 0
