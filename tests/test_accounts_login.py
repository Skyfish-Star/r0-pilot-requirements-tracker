"""INC-03 tests: login, logout and end-other-sessions (API-003, API-005, API-008).

TC-001, TC-002, TC-003, TC-005 and TC-274 are the planned cases; the other tests have no TC and
check the lockout, the address throttle, the slot guard, session rotation and the forced states
that INC-03 builds. They need MariaDB, so they run in CI (CD-01) and are deselected locally with
``-m "not db"``. Every value is generated.

Since INC-07 the item list behind ``/`` and ``/items/`` is the real one (the INC-03 stand-ins of
``urls_accounts`` are gone), so "the next GET answers 200" is checked against the real list.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from django.utils import timezone

from accounts import backend
from accounts.models import LoginFailure, LoginThrottle, PendingLogin, User
from accounts.passwords import verify_password
from accounts.slots import hash_slot
from accounts_support import (
    csrf_token_of,
    make_user,
    new_client,
    notice_area,
    post_with_csrf,
    session_for,
    shared_password,
    signed_in_client,
    text,
    without_csrf,
)
from audit.models import AuditLog
from items_support import make_item
from sessions_app.models import Session

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
    pytest.mark.urls("urls_accounts"),
]

X = "203.0.113.10"
Y = "203.0.113.11"


class Clock:
    """A frozen clock for ``timezone.now``: tests advance it instead of waiting."""

    def __init__(self) -> None:
        self.current = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs: float) -> None:
        self.current += timedelta(**kwargs)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    frozen = Clock()
    monkeypatch.setattr(timezone, "now", frozen)
    return frozen


def login(
    login_name: str, password: str, *, address: str | None = None, **extra: str
) -> tuple[Any, Any]:
    """POST /login with a fresh client; return ``(client, response)``."""
    client = new_client()
    meta = {"REMOTE_ADDR": address} if address else {}
    data = {"login_name": login_name, "password": password, **extra}
    return client, client.post("/login", data, **meta)


def failed(response: Any) -> bool:
    return bool(
        response.status_code == 200 and text("msg.login_failed") in response.content.decode()
    )


@pytest.mark.tc("TC-001", "TC-023")
def test_login_without_mfa_opens_a_session_and_the_next_page_loads() -> None:
    user = make_user("Reporter", prefix="rep")
    client, response = login(user.login_name, shared_password())
    assert response.status_code == 302
    assert response["Location"] == "/"
    assert Session.objects.filter(user_id=user.pk).count() == 1
    item = make_item(user, title="A title for the list of TC-001")
    page = client.get("/")
    assert page.status_code == 200
    body = page.content.decode()
    # The real item list (INC-07): its heading, its table and the stored item. The INC-03 stand-in
    # check `<h1>Items</h1>` is replaced; this one is stricter.
    assert '<h1 class="h3">Items</h1>' in body
    assert "Items, ordered by priority and rank" in body and item.title in body
    assert AuditLog.objects.filter(action="login_success", actor_user_id=user.pk).count() == 1


@pytest.mark.tc("TC-002")
def test_login_with_a_wrong_password_shows_the_generic_message_and_signs_nobody_in() -> None:
    user = make_user("Reporter", prefix="rep")
    client, response = login(user.login_name, "wrong-" + shared_password())
    assert response.status_code == 200
    assert text("msg.login_failed") in response.content.decode()
    # The page may carry an anonymous session for its CSRF secret (15 minutes, SD-04); no
    # session belongs to a user and the cookie, if any, holds no user.
    assert not Session.objects.filter(user_id__isnull=False).exists()
    key = client.cookies.get("__Host-sessionid")
    if key is not None and key.value:
        row = Session.objects.filter(session_key=key.value).first()
        assert row is None or '"uid"' not in row.session_data
    assert client.get("/items/").status_code == 302


@pytest.mark.tc("TC-003")
def test_logout_deletes_the_session_and_the_old_cookie_is_refused() -> None:
    user = make_user("Reporter", prefix="rep")
    key = session_for(user)
    client = signed_in_client(user, key=key, enforce_csrf_checks=True)
    page = client.get("/items/")
    assert page.status_code == 200
    token = csrf_token_of(page.content.decode())

    response = post_with_csrf(client, "/logout", token)
    assert response.status_code == 302
    assert response["Location"] == "/login?reason=logged_out"
    assert text("msg.logged_out") in client.get(response["Location"]).content.decode()
    assert not Session.objects.filter(session_key=key).exists()

    replay = new_client()
    replay.cookies["__Host-sessionid"] = key
    later = replay.get("/items/")
    assert later.status_code == 302
    assert later["Location"].startswith("/login")
    assert "Items" not in later.content.decode()


@pytest.mark.tc("TC-005")
def test_end_others_keeps_this_session_and_ends_the_other() -> None:
    user = make_user("Reporter", prefix="rep")
    s1, s2 = session_for(user), session_for(user)
    first = signed_in_client(user, key=s1, enforce_csrf_checks=True)
    token = csrf_token_of(first.get("/").content.decode())

    response = post_with_csrf(first, "/account/sessions/end-others", token)
    assert response.status_code == 302
    assert response["Location"] == "/?notice=others_ended"
    assert first.get("/").status_code == 200
    assert Session.objects.filter(session_key=s1).exists()

    second = signed_in_client(user, key=s2)
    refused = second.get("/")
    assert refused.status_code == 302
    assert refused["Location"].startswith("/login")
    assert not Session.objects.filter(session_key=s2).exists()


@pytest.mark.tc("TC-274")
def test_end_others_notice_shows_once_in_the_notice_element() -> None:
    user = make_user("Reporter", prefix="rep")
    s1, s2 = session_for(user), session_for(user)
    client = signed_in_client(user, key=s1, enforce_csrf_checks=True)
    token = csrf_token_of(client.get("/").content.decode())

    response = post_with_csrf(client, "/account/sessions/end-others", token)
    assert response["Location"] == "/?notice=others_ended"
    body = client.get(response["Location"]).content.decode()
    assert body.count(text("msg.others_ended")) == 1
    assert text("msg.others_ended") in notice_area(body)
    assert not Session.objects.filter(session_key=s2).exists()


def test_end_others_and_logout_refuse_a_get() -> None:
    user = make_user()
    client = signed_in_client(user)
    assert client.get("/logout").status_code == 405
    assert client.get("/account/sessions/end-others").status_code == 405


@pytest.mark.tc("TC-014")
def test_wrong_name_wrong_password_locked_disabled_and_expired_look_the_same(
    clock: Clock,
) -> None:
    known = make_user(prefix="known")
    locked = make_user(prefix="locked", locked_until=clock() + timedelta(minutes=10))
    disabled = make_user(prefix="off", is_enabled=False)
    expired = make_user(
        prefix="temp",
        must_change_password=True,
        temp_password_expires_at=clock() - timedelta(minutes=1),
    )
    attempts = [
        (known.login_name, "wrong-" + shared_password()),
        ("nobody_" + known.login_name, shared_password()),
        (locked.login_name, shared_password()),
        (disabled.login_name, shared_password()),
        (expired.login_name, shared_password()),
    ]
    bodies = set()
    for name, password in attempts:
        _, response = login(name, password)
        assert response.status_code == 200
        bodies.add(without_csrf(response.content.decode()))
    assert len(bodies) == 1
    assert text("msg.login_failed") in bodies.pop()
    assert not Session.objects.filter(user_id__isnull=False).exists()


def test_every_attempt_runs_exactly_one_verification(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str | None] = []

    def counting(password: str, encoded: str | None) -> tuple[bool, str | None]:
        calls.append(encoded)
        return verify_password(password, encoded)

    monkeypatch.setattr(backend, "verify_password", counting)
    known = make_user(prefix="known")
    disabled = make_user(prefix="off", is_enabled=False)
    login(known.login_name, shared_password())
    login(known.login_name, "wrong-" + shared_password())
    login("nobody_" + known.login_name, shared_password())
    login(disabled.login_name, shared_password())
    assert len(calls) == 4
    assert calls[0] == known.password and calls[1] == known.password
    assert calls[2] is None and calls[3] is None  # the dummy hash stands in


@pytest.mark.tc("TC-010")
def test_five_failures_lock_for_fifteen_minutes_and_a_success_resets(clock: Clock) -> None:
    user = make_user()
    for _ in range(5):
        assert failed(login(user.login_name, "wrong-" + shared_password())[1])
    user.refresh_from_db()
    assert user.failed_login_count == 5
    assert user.locked_until == clock() + timedelta(minutes=15)
    assert AuditLog.objects.filter(action="account_lock", target_id=user.pk).count() == 1
    assert AuditLog.objects.filter(action="login_failure", target_id=user.pk).count() == 5

    clock.advance(minutes=14, seconds=59)
    assert failed(login(user.login_name, shared_password())[1])  # still locked, never extended
    clock.advance(seconds=2)
    _, response = login(user.login_name, shared_password())
    assert response.status_code == 302
    user.refresh_from_db()
    assert (user.failed_login_count, user.locked_until) == (0, None)


@pytest.mark.tc("TC-011")
def test_four_failures_then_a_success_never_lock() -> None:
    user = make_user()
    for _ in range(4):
        login(user.login_name, "wrong-" + shared_password())
    assert login(user.login_name, shared_password())[1].status_code == 302
    for _ in range(4):
        login(user.login_name, "wrong-" + shared_password())
    assert login(user.login_name, shared_password())[1].status_code == 302
    assert not AuditLog.objects.filter(action="account_lock").exists()


def test_temporary_password_works_before_and_fails_after_24_hours(clock: Clock) -> None:
    fresh = make_user(
        prefix="t1",
        must_change_password=True,
        temp_password_expires_at=clock() + timedelta(hours=24),
    )
    old = make_user(
        prefix="t2",
        must_change_password=True,
        temp_password_expires_at=clock() + timedelta(hours=24),
    )
    clock.advance(hours=23)
    assert login(fresh.login_name, shared_password())[1].status_code == 302
    clock.advance(hours=1, minutes=1)
    assert failed(login(old.login_name, shared_password())[1])


@pytest.mark.tc("TC-012")
def test_address_throttle_blocks_before_hashing_for_fifteen_minutes(
    clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    users = [make_user(prefix=f"u{n}") for n in range(12)]
    for user in users[:9]:
        assert failed(login(user.login_name, "wrong-" + shared_password(), address=X)[1])
    assert login(users[9].login_name, shared_password(), address=X)[1].status_code == 302
    assert failed(login(users[10].login_name, "wrong-" + shared_password(), address=X)[1])
    assert LoginFailure.objects.count() == 10
    assert LoginThrottle.objects.count() == 1

    calls: list[object] = []
    real: Callable[..., Any] = backend.verify_password

    def counting(*args: Any) -> Any:
        calls.append(args)
        return real(*args)

    monkeypatch.setattr(backend, "verify_password", counting)
    _, blocked = login(users[11].login_name, shared_password(), address=X)
    assert blocked.status_code == 429
    assert text("msg.too_many") in blocked.content.decode()
    assert blocked["Retry-After"] == "60"
    assert calls == []  # refused before any hashing
    assert login(users[11].login_name, shared_password(), address=Y)[1].status_code == 302
    assert len(calls) == 1  # only the login from Y hashed

    clock.advance(minutes=14, seconds=59)
    assert login(users[10].login_name, shared_password(), address=X)[1].status_code == 429
    assert len(calls) == 1
    clock.advance(seconds=2)
    assert login(users[10].login_name, shared_password(), address=X)[1].status_code == 302

    # One audit entry for the block, with the address; the refused requests wrote none.
    throttle_rows = AuditLog.objects.filter(action="throttle")
    assert throttle_rows.count() == 1
    assert bytes(throttle_rows.get().actor_address) == bytes([203, 0, 113, 10])
    failure_rows = AuditLog.objects.filter(action="login_failure")
    assert {bytes(row.actor_address) for row in failure_rows} == {bytes([203, 0, 113, 10])}


def test_unknown_account_failures_count_against_the_address_only() -> None:
    for _ in range(3):
        login("nobody_" + make_user().login_name, shared_password(), address=X)
    assert LoginFailure.objects.filter(user_id__isnull=True).count() == 3
    assert not User.objects.filter(failed_login_count__gt=0).exists()


def test_busy_hash_slots_answer_429_and_count_nothing(settings: Any, tmp_path: Path) -> None:
    settings.TRACKER_SLOT_DIR = str(tmp_path)
    user = make_user()
    with hash_slot(), hash_slot():
        _, response = login(user.login_name, shared_password())
    assert response.status_code == 429
    assert text("msg.too_many") in response.content.decode()
    assert LoginFailure.objects.count() == 0
    user.refresh_from_db()
    assert user.failed_login_count == 0
    assert login(user.login_name, shared_password())[1].status_code == 302  # slots free again


def test_login_cycles_the_session_key_and_the_old_key_is_dead() -> None:
    user = make_user()
    client = new_client()
    form = client.get("/login")
    before = client.cookies["__Host-sessionid"].value
    assert Session.objects.filter(session_key=before).exists()
    assert form.status_code == 200
    response = client.post("/login", {"login_name": user.login_name, "password": shared_password()})
    after = client.cookies["__Host-sessionid"].value
    assert response.status_code == 302
    assert after != before
    assert not Session.objects.filter(session_key=before).exists()
    assert Session.objects.get(session_key=after).user_id == user.pk


@pytest.mark.tc("TC-023")
def test_an_account_with_totp_is_not_signed_in_by_the_password_alone() -> None:
    """INC-04 replaced the INC-03 fail-closed branch: the password alone opens a pending record."""
    user = make_user(totp=True)
    client, response = login(user.login_name, shared_password())
    assert (response.status_code, response["Location"]) == (302, "/login/code")
    assert "__Host-pendinglogin" in client.cookies
    assert PendingLogin.objects.filter(user_id=user.pk).count() == 1
    assert not Session.objects.filter(user_id__isnull=False).exists()
    user.refresh_from_db()
    assert user.failed_login_count == 0  # a right password is not a failure


def test_next_is_followed_only_when_it_is_a_safe_in_site_path() -> None:
    user = make_user()
    _, safe = login(user.login_name, shared_password(), next="/items/")
    assert safe["Location"] == "/items/"
    for unsafe in ("//evil.example/x", "https://evil.example/", "/\\evil.example", "/login"):
        _, response = login(user.login_name, shared_password(), next=unsafe)
        assert response["Location"] == "/"


def test_login_page_messages_come_from_the_reason_allowlist() -> None:
    client = new_client()
    for reason, key in (
        ("session_expired", "msg.session_expired"),
        ("logged_out", "msg.logged_out"),
        ("login_timeout", "msg.login_timeout"),
    ):
        assert text(key) in client.get(f"/login?reason={reason}").content.decode()
    body = client.get("/login?reason=<b>made up</b>").content.decode()
    assert "made up" not in body
    assert notice_area(body).strip() == ""


def test_a_signed_in_user_opening_the_login_page_goes_to_the_list() -> None:
    response = signed_in_client(make_user()).get("/login")
    assert response.status_code == 302
    assert response["Location"] == "/"


@pytest.mark.tc("TC-041")
def test_a_disabled_user_loses_the_session_at_the_next_request() -> None:
    user = make_user()
    key = session_for(user)
    client = signed_in_client(user, key=key)
    assert client.get("/items/").status_code == 200
    User.objects.filter(pk=user.pk).update(is_enabled=False)
    response = client.get("/items/")
    assert response.status_code == 302
    assert not Session.objects.filter(session_key=key).exists()


def test_forced_password_change_allows_only_that_screen_and_logout() -> None:
    user = make_user(must_change_password=True)
    client = signed_in_client(user)
    redirect = client.get("/items/")
    assert (redirect.status_code, redirect["Location"]) == (302, "/account/password")
    page = client.get("/account/password")
    body = page.content.decode()
    assert page.status_code == 200
    assert text("msg.must_change") in body
    assert "Log out other sessions" not in body and "Authenticator app" not in body
    assert client.get("/account/mfa/enrol").status_code == 302
    # Logout is allowed in the forced state.
    strict = signed_in_client(user, enforce_csrf_checks=True)
    token = csrf_token_of(strict.get("/account/password").content.decode())
    response = post_with_csrf(strict, "/logout", token)
    assert (response.status_code, response["Location"]) == (302, "/login?reason=logged_out")


def test_an_admin_without_totp_is_sent_to_enrolment_after_the_password_is_set() -> None:
    admin = make_user("Admin", prefix="adm", totp=False)
    client = signed_in_client(admin)
    response = client.get("/items/")
    assert (response.status_code, response["Location"]) == (302, "/account/mfa/enrol")
    assert client.get("/account/mfa/enrol").status_code == 200
    enrolled = signed_in_client(make_user("Admin", prefix="adm2", totp=True))
    assert enrolled.get("/items/").status_code == 200


def test_a_login_post_without_a_csrf_token_is_refused_and_changes_nothing() -> None:
    """Proof of the CSRF control behind the nosemgrep marker on the login form."""
    user = make_user()
    client = new_client(enforce_csrf_checks=True)
    before = Session.objects.count()
    response = client.post("/login", {"login_name": user.login_name, "password": shared_password()})
    assert response.status_code == 403
    assert Session.objects.count() == before
    assert LoginFailure.objects.count() == 0
    assert "__Host-sessionid" not in client.cookies


def test_a_null_origin_stays_refused_and_the_real_origin_is_accepted() -> None:
    """D-06 / VD-07: with ``Referrer-Policy: same-origin`` a browser sends the real Origin on a
    same-origin POST. ``Origin: null`` is never trusted, even with a valid CSRF token."""
    user = make_user("Reporter", prefix="rep")
    key = session_for(user)
    client = signed_in_client(user, key=key, enforce_csrf_checks=True)
    page = client.get("/items/")
    assert page.status_code == 200
    assert page["Referrer-Policy"] == "same-origin"
    token = csrf_token_of(page.content.decode())

    refused = client.post("/logout", {"csrfmiddlewaretoken": token}, HTTP_ORIGIN="null")
    assert refused.status_code == 403
    assert Session.objects.filter(session_key=key).exists()  # nothing changed

    accepted = post_with_csrf(client, "/logout", token)  # Origin: https://testserver
    assert accepted.status_code == 302
    assert accepted["Location"] == "/login?reason=logged_out"
    assert not Session.objects.filter(session_key=key).exists()
