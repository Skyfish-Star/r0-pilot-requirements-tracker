"""INC-04 tests: the code step, TOTP, recovery codes and enrolment (API-004, API-007).

TC-018, TC-019, TC-020, TC-022, TC-025, TC-217, TC-251, TC-252, TC-253, TC-269, TC-324 and TC-325
are the planned cases; the other tests have no TC and check the lockout and throttle counts
(SEC-070), the pending record, replay, key rotation, the QR code and the CSRF controls. They need
MariaDB, so they run in CI (CD-01) and are deselected locally with ``-m "not db"``. TC-213 and
TC-214 are in ``test_accounts_mfa_units.py``. Every value is generated.

Since INC-07 the item list behind ``/`` and ``/items/`` is the real one (the INC-03 stand-ins of
``urls_accounts`` are gone), so "reaches the item list" is checked against the real page.
"""

from __future__ import annotations

import hashlib
import re
from datetime import timedelta
from typing import Any

import pytest

from accounts import crypto, pending, recovery
from accounts.models import LoginFailure, LoginThrottle, PendingLogin, RecoveryCode, User
from accounts_support import (
    FakeBreachService,
    csrf_token_of,
    current_code,
    make_user,
    new_client,
    new_password,
    notice_area,
    post_with_csrf,
    secret_of,
    shared_password,
    signed_in_client,
    text,
    wrong_code,
)
from audit.models import AuditLog
from policy.rules import can
from sessions_app.models import Session
from tracker.errors import conflict_messages

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
    pytest.mark.urls("urls_accounts"),
]

ENROL = "/account/mfa/enrol"
PASSWORD = "/account/password"
RECOVERY_ITEM = re.compile(r'<li class="list-group-item font-monospace">([a-z2-7-]+)</li>')
SECRET_FIELD = re.compile(r'id="id_secret" value="([^"]+)"')


def password_step(user: User, *, address: str | None = None, **extra: str) -> tuple[Any, Any]:
    """POST /login with a fresh client (the password step); return ``(client, response)``."""
    client = new_client()
    meta = {"REMOTE_ADDR": address} if address else {}
    data = {"login_name": user.login_name, "password": shared_password(), **extra}
    return client, client.post("/login", data, **meta)


def submit_code(client: Any, code: str, *, address: str | None = None, **extra: str) -> Any:
    meta = {"REMOTE_ADDR": address} if address else {}
    return client.post("/login/code", {"code": code, **extra}, **meta)


def code_failed(response: Any) -> bool:
    return bool(
        response.status_code == 200 and text("msg.code_failed") in response.content.decode()
    )


def sessions_of(user: User) -> int:
    return Session.objects.filter(user_id=user.pk).count()


def pending_secret(user: User) -> str:
    user.refresh_from_db()
    assert user.totp_pending_enc is not None
    return crypto.decrypt(user.totp_pending_enc)


def enrol(client: Any, user: User, clock: Any) -> tuple[Any, list[str]]:
    """POST ``step=start`` then ``step=confirm`` with a valid code; return the confirm response."""
    assert client.post(ENROL, {"step": "start"}).status_code == 302
    secret = pending_secret(user)
    response = client.post(ENROL, {"step": "confirm", "code": current_code(secret, clock)})
    assert response.status_code == 200
    return response, RECOVERY_ITEM.findall(response.content.decode())


def change_password(client: Any, current: str, new: str) -> Any:
    return client.post(
        PASSWORD, {"current_password": current, "new_password": new, "new_password2": new}
    )


def temp_user(role: str, clock: Any, **extra: Any) -> User:
    return make_user(
        role,
        prefix=role[:3].lower(),
        must_change_password=True,
        temp_password_expires_at=clock.current + timedelta(hours=5),
        **extra,
    )


@pytest.mark.tc("TC-018")
@pytest.mark.parametrize("role", ["Admin", "Reporter"])
def test_a_session_exists_only_after_a_valid_code_or_an_unused_recovery_code(
    role: str, clock: Any
) -> None:
    user = make_user(role, prefix=role[:3].lower(), totp=True)
    secret = secret_of(user)
    codes = recovery.issue(user)

    client, response = password_step(user)  # password, then no code
    assert (response.status_code, response["Location"]) == (302, "/login/code")
    assert client.get("/login/code").status_code == 200
    assert code_failed(submit_code(client, ""))
    assert sessions_of(user) == 0

    wrong = submit_code(client, wrong_code(secret, clock))  # password, then a wrong code
    assert code_failed(wrong)
    assert sessions_of(user) == 0

    valid = submit_code(client, current_code(secret, clock))  # same pending record, valid code
    assert (valid.status_code, valid["Location"]) == (302, "/")
    assert sessions_of(user) == 1

    other, _ = password_step(user)  # password, then an unused recovery code
    used = submit_code(other, codes[0])
    assert (used.status_code, used["Location"]) == (302, "/")
    assert sessions_of(user) == 2
    assert RecoveryCode.objects.filter(user=user, used_at__isnull=False).count() == 1


@pytest.mark.tc("TC-019")
def test_a_temporary_password_holds_every_user_at_the_password_screen(
    breach: FakeBreachService, clock: Any
) -> None:
    for role in ("Reporter", "Triager"):
        user = temp_user(role, clock)
        client, response = password_step(user)
        assert (response.status_code, response["Location"]) == (302, "/")
        for path in ("/", "/items/", ENROL):
            held = client.get(path)
            assert (held.status_code, held["Location"]) == (302, PASSWORD)
        assert client.get(PASSWORD).status_code == 200
        changed = change_password(client, shared_password(), new_password())
        assert changed.status_code == 302
        assert client.get("/").status_code == 200

    admin = temp_user("Admin", clock)  # not enrolled: only enrolment follows the change
    client, response = password_step(admin)
    assert response.status_code == 302
    assert client.get("/")["Location"] == PASSWORD
    changed = change_password(client, shared_password(), new_password())
    assert changed["Location"] == f"{ENROL}?notice=pw_changed"
    for path in ("/", "/items/"):
        assert client.get(path)["Location"] == ENROL
    assert client.get(ENROL).status_code == 200
    enrol(client, admin, clock)
    assert client.get("/").status_code == 200

    enrolled = temp_user("Admin", clock, totp=True)  # enrolled: the code step, then the password
    secret = secret_of(enrolled)
    client, response = password_step(enrolled)
    assert (response.status_code, response["Location"]) == (302, "/login/code")
    assert submit_code(client, current_code(secret, clock)).status_code == 302
    assert client.get("/")["Location"] == PASSWORD
    assert change_password(client, shared_password(), new_password()).status_code == 302
    assert client.get("/").status_code == 200
    assert can(User.objects.get(pk=enrolled.pk), "manage_users")


@pytest.mark.tc("TC-020")
def test_an_admin_without_a_secret_is_sent_to_enrolment_until_a_valid_code(clock: Any) -> None:
    admin = make_user("Admin", prefix="adm")
    client, response = password_step(admin)
    assert response.status_code == 302
    redirect = client.get("/")
    assert (redirect.status_code, redirect["Location"]) == (302, ENROL)
    page = client.get(ENROL)
    assert page.status_code == 200
    assert text("msg.must_enrol") in page.content.decode()
    response, codes = enrol(client, admin, clock)
    assert len(codes) == 10
    assert client.get("/").status_code == 200


@pytest.mark.tc("TC-022")
def test_enrolment_makes_the_code_necessary_and_a_second_enrolment_is_a_409(clock: Any) -> None:
    rep = make_user("Reporter", prefix="rep")
    rep2 = make_user("Reporter", prefix="rep")
    client, response = password_step(rep)
    assert response.status_code == 302
    enrol(client, rep, clock)
    secret = secret_of(rep)
    assert client.post("/logout").status_code == 302

    again, response = password_step(rep)  # the password alone gives no session
    assert (response.status_code, response["Location"]) == (302, "/login/code")
    assert sessions_of(rep) == 0
    clock.advance(seconds=30)  # the enrolment code's step may not be used again
    assert submit_code(again, current_code(secret, clock)).status_code == 302
    assert sessions_of(rep) == 1

    second = again.post(ENROL, {"step": "start"})
    assert second.status_code == 409
    assert text("msg.already_enrolled") in second.content.decode()

    _, response = password_step(rep2)  # a user who never enrols logs in with the password only
    assert (response.status_code, response["Location"]) == (302, "/")
    assert sessions_of(rep2) == 1


@pytest.mark.tc("TC-025", "TC-026")
def test_the_ten_recovery_codes_are_shown_once_and_each_works_once(clock: Any) -> None:
    rep = make_user("Reporter", prefix="rep")
    client = signed_in_client(rep)
    response, codes = enrol(client, rep, clock)
    body = response.content.decode()
    assert len(codes) == 10 and len(set(codes)) == 10
    assert text("msg.recovery_once") in body
    assert response["Cache-Control"] == "no-store"
    assert RecoveryCode.objects.filter(user=rep, used_at__isnull=True).count() == 10

    later = [
        client.get(ENROL),  # GET again
        client.post(ENROL, {"step": "confirm", "code": current_code(secret_of(rep), clock)}),
        client.get("/"),
    ]
    for page in later:
        assert not any(code in page.content.decode() for code in codes)
    assert [page.status_code for page in later] == [409, 409, 200]

    before = sessions_of(rep)  # the signed-in test session
    first, _ = password_step(rep)
    assert submit_code(first, codes[3]).status_code == 302
    assert RecoveryCode.objects.filter(user=rep, used_at__isnull=False).count() == 1
    second, _ = password_step(rep)
    assert code_failed(submit_code(second, codes[3]))
    assert sessions_of(rep) == before + 1


@pytest.mark.tc("TC-217")
def test_the_already_enrolled_409_is_on_the_allowlist_and_other_codes_are_not_shown() -> None:
    rep = make_user("Reporter", prefix="rep", totp=True)
    client = signed_in_client(rep, raise_request_exception=False)
    refused = client.post(ENROL, {"step": "start"})
    assert refused.status_code == 409
    assert text("msg.already_enrolled") in refused.content.decode()
    assert conflict_messages["already_enrolled"] == text("msg.already_enrolled")
    for code in ("stale", "already_submitted", "confirm_expired"):
        page = client.get(f"/test/conflict/{code}")
        body = page.content.decode()
        assert page.status_code == 409
        assert conflict_messages[code] in body
        assert all(
            message not in body for other, message in conflict_messages.items() if other != code
        )
    unknown = client.get("/test/conflict/made_up_code")  # never reaches the 409 page
    assert unknown.status_code == 500
    assert "made_up_code" not in unknown.content.decode()


@pytest.mark.tc("TC-251")
def test_a_get_of_the_enrolment_page_changes_nothing() -> None:
    rep = make_user("Reporter", prefix="rep")
    client = signed_in_client(rep)
    for _ in range(2):
        page = client.get(ENROL)
        body = page.content.decode()
        assert page.status_code == 200
        assert "Start enrolment" in body and 'id="id_secret"' not in body and "<svg" not in body
        rep.refresh_from_db()
        assert rep.totp_pending_enc is None

    other = make_user("Reporter", prefix="rep")
    client = signed_in_client(other)
    assert client.post(ENROL, {"step": "start"}).status_code == 302
    other.refresh_from_db()
    stored = bytes(other.totp_pending_enc)
    client.get(ENROL)
    client.get(ENROL, HTTP_SEC_FETCH_SITE="cross-site")
    client.get(ENROL)
    other.refresh_from_db()
    assert bytes(other.totp_pending_enc) == stored


@pytest.mark.tc("TC-252")
def test_step_start_twice_keeps_the_first_secret() -> None:
    rep = make_user("Reporter", prefix="rep")
    client = signed_in_client(rep, enforce_csrf_checks=True)
    token = csrf_token_of(client.get(ENROL).content.decode())
    shown: list[str] = []
    stored: list[bytes] = []
    for _ in range(2):
        response = post_with_csrf(client, ENROL, token, {"step": "start"})
        assert (response.status_code, response["Location"]) == (302, ENROL)
        page = client.get(ENROL).content.decode()
        field = SECRET_FIELD.search(page)
        assert field is not None
        shown.append(field.group(1).replace(" ", ""))
        rep.refresh_from_db()
        stored.append(bytes(rep.totp_pending_enc))
    assert shown[0] == shown[1] == pending_secret(rep)
    assert stored[0] == stored[1]


@pytest.mark.tc("TC-253")
def test_the_enrolment_page_after_a_forced_password_change_shows_the_notice_once(
    breach: FakeBreachService, clock: Any
) -> None:
    admin = temp_user("Admin", clock)
    client = signed_in_client(admin)
    response = change_password(client, shared_password(), new_password())
    assert response["Location"] == f"{ENROL}?notice=pw_changed"
    body = client.get(response["Location"]).content.decode()
    assert text("msg.pw_changed") in notice_area(body)
    assert body.count(text("msg.pw_changed")) == 1
    bogus = client.get(f"{ENROL}?notice=bogus").content.decode()
    assert text("msg.pw_changed") not in bogus
    assert "<p" not in notice_area(bogus)


@pytest.mark.tc("TC-269")
def test_an_htmx_enrolment_post_by_an_enrolled_user_gets_the_notice_fragment() -> None:
    client = signed_in_client(make_user("Reporter", prefix="rep", totp=True))
    response = client.post(ENROL, {"step": "start"}, HTTP_HX_REQUEST="true")
    assert response.status_code == 409
    assert response["X-Error-Fragment"] == "1"
    assert text("msg.already_enrolled") in response.content.decode()
    assert "<html" not in response.content.decode()


@pytest.mark.tc("TC-324")
def test_the_pending_record_lives_five_minutes_and_an_expired_one_goes_to_the_timeout(
    clock: Any,
) -> None:
    rep = make_user("Reporter", prefix="rep", totp=True)
    secret = secret_of(rep)
    first, _ = password_step(rep)  # P1 and P2 start at the same frozen time t0
    second, _ = password_step(rep)
    assert PendingLogin.objects.filter(user_id=rep.pk).count() == 2

    clock.advance(minutes=4, seconds=59)
    success = submit_code(first, current_code(secret, clock))
    assert (success.status_code, success["Location"]) == (302, "/")
    assert sessions_of(rep) == 1

    clock.advance(seconds=2)  # t0 plus 5 min 01 s
    late = submit_code(second, current_code(secret, clock))
    assert (late.status_code, late["Location"]) == (302, "/login?reason=login_timeout")
    page = second.get(late["Location"])
    assert text("msg.login_timeout") in page.content.decode()
    assert sessions_of(rep) == 1  # no session for P2
    assert PendingLogin.objects.filter(user_id=rep.pk).count() == 0


@pytest.mark.tc("TC-325")
def test_the_one_code_field_is_normalised_and_routed_by_shape(
    clock: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    rep = make_user("Reporter", prefix="rep", totp=True)
    secret = secret_of(rep)
    codes = recovery.issue(rep)
    calls: list[str] = []
    real = recovery.compute_hmac

    def counting(key: str, code: str) -> bytes:
        calls.append(code)
        return real(key, code)

    monkeypatch.setattr(recovery, "compute_hmac", counting)

    def attempt(value: str) -> tuple[Any, int]:
        client, _ = password_step(rep)  # one fresh pending login per input
        before = len(calls)
        return submit_code(client, value), len(calls) - before

    earlier = current_code(secret, clock, -1)  # two steps of the window, so no replay between them
    current = current_code(secret, clock, 0)
    for typed in (f"{earlier[:3]} {earlier[3:]}", f"{current[:3]}-{current[3:]}"):  # (a), (b)
        response, hmacs = attempt(typed)
        assert (response.status_code, response["Location"]) == (302, "/")
        assert hmacs == 0
    response, hmacs = attempt(codes[0].upper())  # (c) upper case, a hyphen after every 4th
    assert (response.status_code, response["Location"]) == (302, "/")
    assert 1 <= hmacs <= 2
    assert sessions_of(rep) == 3
    assert RecoveryCode.objects.filter(user=rep, used_at__isnull=False).count() == 1
    rep.refresh_from_db()
    assert rep.failed_login_count == 0

    response, hmacs = attempt("1234567")  # (d) seven digits: a recovery code, at most two HMACs
    assert code_failed(response)
    assert 1 <= hmacs <= 2
    rep.refresh_from_db()
    assert (rep.failed_login_count, LoginFailure.objects.count()) == (1, 1)

    response, hmacs = attempt(wrong_code(secret, clock))  # (e) six digits: TOTP, no HMAC
    assert code_failed(response)
    assert hmacs == 0
    rep.refresh_from_db()
    assert (rep.failed_login_count, LoginFailure.objects.count()) == (2, 2)
    assert sessions_of(rep) == 3


def test_wrong_codes_count_toward_the_lockout_and_a_locked_account_refuses_a_right_code(
    clock: Any,
) -> None:
    """SEC-070: five wrong codes lock the account for 15 minutes; a right code is then refused."""
    rep = make_user("Reporter", prefix="rep", totp=True)
    secret = secret_of(rep)
    client, _ = password_step(rep)
    for number in range(5):  # a wrong TOTP code and a wrong recovery code count alike
        value = wrong_code(secret, clock) if number % 2 else "q" * 16
        assert code_failed(submit_code(client, value))
    rep.refresh_from_db()
    assert rep.locked_until is not None and rep.failed_login_count == 5
    assert AuditLog.objects.filter(action="account_lock", target_id=rep.pk).count() == 1

    refused = submit_code(client, current_code(secret, clock))
    assert code_failed(refused)
    assert sessions_of(rep) == 0
    rep.refresh_from_db()
    assert rep.failed_login_count == 5  # a failure while locked changes nothing
    _, login = password_step(rep)  # and the password step is refused too
    assert login.status_code == 200 and text("msg.login_failed") in login.content.decode()

    clock.advance(minutes=15, seconds=1)  # the lock has run out
    fresh, response = password_step(rep)
    assert response.status_code == 302
    assert submit_code(fresh, current_code(secret, clock)).status_code == 302
    rep.refresh_from_db()
    assert (rep.failed_login_count, rep.locked_until) == (0, None)


def test_wrong_codes_feed_the_address_throttle(clock: Any) -> None:
    """SEC-070 and SEC-005: ten wrong codes from one address block it, then 429."""
    rep = make_user("Reporter", prefix="rep", totp=True)
    secret = secret_of(rep)
    client, _ = password_step(rep, address="203.0.113.20")
    for _ in range(10):
        assert code_failed(submit_code(client, wrong_code(secret, clock), address="203.0.113.20"))
    assert LoginFailure.objects.count() == 10
    assert LoginThrottle.objects.count() == 1
    blocked = submit_code(client, current_code(secret, clock), address="203.0.113.20")
    assert blocked.status_code == 429
    assert text("msg.too_many") in blocked.content.decode()
    assert sessions_of(rep) == 0
    elsewhere = submit_code(client, "x", address="203.0.113.21")
    assert elsewhere.status_code == 200  # another address is not blocked


@pytest.mark.tc("TC-024")
def test_a_totp_code_cannot_be_used_twice(clock: Any) -> None:
    rep = make_user("Reporter", prefix="rep", totp=True)
    secret = secret_of(rep)
    code = current_code(secret, clock)
    first, _ = password_step(rep)
    assert submit_code(first, code).status_code == 302
    second, _ = password_step(rep)
    assert code_failed(submit_code(second, code))
    clock.advance(seconds=30)
    assert submit_code(second, current_code(secret, clock)).status_code == 302
    rep.refresh_from_db()
    assert rep.last_totp_step is not None


def test_the_confirming_code_of_the_enrolment_cannot_be_replayed_at_login(clock: Any) -> None:
    rep = make_user("Reporter", prefix="rep")
    client = signed_in_client(rep)
    enrol(client, rep, clock)
    secret = secret_of(rep)
    again, _ = password_step(rep)
    assert code_failed(submit_code(again, current_code(secret, clock)))


def test_a_missing_or_unknown_pending_cookie_goes_back_to_the_login_page() -> None:
    client = new_client()
    for response in (client.get("/login/code"), client.post("/login/code", {"code": "1"})):
        assert (response.status_code, response["Location"]) == (302, "/login")
    client.cookies[pending.COOKIE_NAME] = "not-a-token"
    assert client.get("/login/code")["Location"] == "/login"


def test_an_expired_record_is_deleted_and_its_cookie_cleared(clock: Any) -> None:
    rep = make_user("Reporter", prefix="rep", totp=True)
    client, _ = password_step(rep)
    assert client.get("/login/code").status_code == 200
    clock.advance(minutes=5)  # exactly five minutes: expired
    response = client.get("/login/code")
    assert (response.status_code, response["Location"]) == (302, "/login?reason=login_timeout")
    assert response.cookies[pending.COOKIE_NAME]["max-age"] == 0
    assert PendingLogin.objects.count() == 0


def test_the_pending_cookie_holds_a_token_and_the_table_only_its_hash(clock: Any) -> None:
    rep = make_user("Reporter", prefix="rep", totp=True)
    client, response = password_step(rep)
    cookie = response.cookies[pending.COOKIE_NAME]
    assert cookie["secure"] and cookie["httponly"]
    assert cookie["samesite"] == "Strict" and cookie["path"] == "/"
    assert cookie["max-age"] == 300 and not cookie["domain"]
    row = PendingLogin.objects.get(user_id=rep.pk)
    assert bytes(row.token_hash) == hashlib.sha256(cookie.value.encode()).digest()
    assert row.expires_at - row.created_at == timedelta(minutes=5)
    assert Session.objects.filter(user_id__isnull=False).count() == 0  # no privileges


def test_the_validated_next_travels_through_the_code_step(clock: Any) -> None:
    rep = make_user("Reporter", prefix="rep", totp=True)
    secret = secret_of(rep)
    client, response = password_step(rep, next="/items/")
    assert response["Location"] == "/login/code?next=%2Fitems%2F"
    page = client.get(response["Location"]).content.decode()
    assert 'name="next" value="/items/"' in page
    done = submit_code(client, current_code(secret, clock), next="/items/")
    assert (done.status_code, done["Location"]) == (302, "/items/")

    other, response = password_step(rep, next="//evil.example/x")
    assert response["Location"] == "/login/code"
    clock.advance(seconds=30)
    done = submit_code(other, current_code(secret, clock), next="https://evil.example/")
    assert done["Location"] == "/"


def test_a_user_who_lost_the_secret_or_the_account_leaves_the_code_step(clock: Any) -> None:
    for change in ({"totp_secret_enc": None}, {"is_enabled": False}):
        rep = make_user("Reporter", prefix="rep", totp=True)
        client, _ = password_step(rep)
        User.objects.filter(pk=rep.pk).update(**change)
        response = submit_code(client, "123456")
        assert (response.status_code, response["Location"]) == (302, "/login")
        assert PendingLogin.objects.filter(user_id=rep.pk).count() == 0


def test_a_signed_in_user_opening_the_code_step_goes_to_the_list() -> None:
    response = signed_in_client(make_user()).get("/login/code")
    assert (response.status_code, response["Location"]) == (302, "/")


@pytest.mark.tc("TC-026")
def test_recovery_codes_are_stored_only_as_keyed_hashes(settings: Any) -> None:
    rep = make_user("Reporter", prefix="rep", totp=True)
    codes = recovery.issue(rep)
    key = settings.TRACKER_RECOVERY_KEYS[0]
    stored = {bytes(row.code_hmac) for row in RecoveryCode.objects.filter(user=rep)}
    expected = {recovery.compute_hmac(key, code.replace("-", "")) for code in codes}
    assert stored == expected and len(stored) == 10
    assert all(len(value) == 32 for value in stored)
    again = recovery.issue(rep)  # a new set replaces the old one
    assert RecoveryCode.objects.filter(user=rep).count() == 10
    assert set(again).isdisjoint(codes)


def test_a_recovery_code_of_the_previous_key_still_works_during_a_rotation(settings: Any) -> None:
    rep = make_user("Reporter", prefix="rep", totp=True)
    old_key = settings.TRACKER_RECOVERY_KEYS[0]
    codes = recovery.issue(rep)
    settings.TRACKER_RECOVERY_KEYS = ("new-" + old_key, old_key)
    client, _ = password_step(rep)
    assert submit_code(client, codes[0]).status_code == 302
    settings.TRACKER_RECOVERY_KEYS = ("new-" + old_key,)  # the old key is gone: no code verifies
    other, _ = password_step(rep)
    assert code_failed(submit_code(other, codes[1]))


def test_the_audit_log_tells_a_totp_login_from_a_recovery_login(clock: Any) -> None:
    rep = make_user("Reporter", prefix="rep", totp=True)
    secret = secret_of(rep)
    codes = recovery.issue(rep)
    client, _ = password_step(rep)
    submit_code(client, current_code(secret, clock))
    rows = AuditLog.objects.filter(actor_user_id=rep.pk)
    assert [row.action for row in rows] == ["login_success"] and rows[0].detail is None
    other, _ = password_step(rep)
    submit_code(other, codes[0])
    rows = AuditLog.objects.filter(actor_user_id=rep.pk).order_by("id")
    assert [row.action for row in rows] == ["login_success", "login_success", "recovery_code_used"]
    assert rows[1].detail == "recovery"


def test_enrolment_is_audited_without_a_secret_or_a_code(clock: Any) -> None:
    rep = make_user("Reporter", prefix="rep")
    client = signed_in_client(rep)
    _, codes = enrol(client, rep, clock)
    row = AuditLog.objects.get(action="mfa_enrol")
    assert (row.actor_user_id, row.target_id, row.detail) == (rep.pk, rep.pk, None)
    dump = " ".join(str(value) for value in row.__dict__.values())
    assert secret_of(rep) not in dump and not any(code in dump for code in codes)


def test_a_wrong_enrolment_code_keeps_the_secret_and_shows_the_error(clock: Any) -> None:
    rep = make_user("Reporter", prefix="rep")
    client = signed_in_client(rep)
    client.post(ENROL, {"step": "start"})
    secret = pending_secret(rep)
    response = client.post(ENROL, {"step": "confirm", "code": wrong_code(secret, clock)})
    body = response.content.decode()
    assert response.status_code == 200
    assert text("msg.enrol_code_wrong") in notice_area(body)
    assert secret in SECRET_FIELD.search(body).group(1).replace(" ", "")  # type: ignore[union-attr]
    rep.refresh_from_db()
    assert rep.totp_secret_enc is None and pending_secret(rep) == secret
    assert RecoveryCode.objects.filter(user=rep).count() == 0
    assert (rep.failed_login_count, LoginFailure.objects.count()) == (0, 0)
    empty = client.post(ENROL, {"step": "confirm", "code": ""})
    assert empty.status_code == 200 and text("msg.enrol_code_wrong") in empty.content.decode()


def test_a_confirm_without_a_pending_secret_or_an_unknown_step_is_a_400() -> None:
    client = signed_in_client(make_user("Reporter", prefix="rep"))
    assert client.post(ENROL, {"step": "confirm", "code": "123456"}).status_code == 400
    assert client.post(ENROL, {"step": "other"}).status_code == 400
    assert client.post(ENROL, {}).status_code == 400


def test_an_enrolled_user_gets_a_409_on_the_page_too() -> None:
    client = signed_in_client(make_user("Reporter", prefix="rep", totp=True))
    response = client.get(ENROL)
    assert response.status_code == 409
    assert text("msg.already_enrolled") in response.content.decode()


def test_the_qr_code_is_an_inline_svg_with_presentation_attributes_only() -> None:
    rep = make_user("Reporter", prefix="rep")
    client = signed_in_client(rep)
    client.post(ENROL, {"step": "start"})
    response = client.get(ENROL)
    body = response.content.decode()
    svg = re.search(r"<svg.*?</svg>", body, re.S)
    assert svg is not None and body.count("<svg") == 1
    markup = svg.group(0)
    assert response["Cache-Control"] == "no-store"
    for forbidden in ("style", "class=", "<script", "data:", "href", "<image", "onload"):
        assert forbidden not in markup
    assert 'role="img"' in markup and "<title" in markup and "viewBox" in markup
    assert "<img" not in body and "data:" not in body and "style=" not in body
    assert "<style" not in body
    assert re.search(r'<path d="(M\d+,\d+h\d+v1h-\d+z)+" fill="#000000" stroke="none"/>', markup)
    assert secret_of_page(body) == pending_secret(rep)


def secret_of_page(body: str) -> str:
    field = SECRET_FIELD.search(body)
    assert field is not None
    return field.group(1).replace(" ", "")


def test_a_login_code_post_without_a_csrf_token_is_refused_and_changes_nothing(
    clock: Any,
) -> None:
    rep = make_user("Reporter", prefix="rep", totp=True)
    secret = secret_of(rep)
    client = new_client(enforce_csrf_checks=True)
    token = csrf_token_of(client.get("/login").content.decode())
    step = post_with_csrf(
        client, "/login", token, {"login_name": rep.login_name, "password": shared_password()}
    )
    assert step.status_code == 302
    refused = client.post("/login/code", {"code": current_code(secret, clock)})
    assert refused.status_code == 403
    assert sessions_of(rep) == 0
    rep.refresh_from_db()
    assert (rep.last_totp_step, rep.failed_login_count) == (None, 0)
    assert PendingLogin.objects.filter(user_id=rep.pk).count() == 1


def test_an_enrolment_post_without_a_csrf_token_is_refused_and_changes_nothing() -> None:
    rep = make_user("Reporter", prefix="rep")
    client = signed_in_client(rep, enforce_csrf_checks=True)
    response = client.post(ENROL, {"step": "start"})
    assert response.status_code == 403
    rep.refresh_from_db()
    assert rep.totp_pending_enc is None
    assert AuditLog.objects.filter(action="access_denied").count() == 0  # a CSRF failure


def test_a_password_that_is_right_does_not_reset_the_counter_of_a_totp_account() -> None:
    rep = make_user("Reporter", prefix="rep", totp=True, failed_login_count=3)
    _, response = password_step(rep)
    assert response.status_code == 302
    rep.refresh_from_db()
    assert rep.failed_login_count == 3  # only the code step resets it


def test_a_code_of_another_account_does_not_complete_a_pending_login(clock: Any) -> None:
    first = make_user("Reporter", prefix="one", totp=True)
    second = make_user("Reporter", prefix="two", totp=True)
    client, _ = password_step(first)
    done = submit_code(client, current_code(secret_of(second), clock))  # the other's secret
    assert code_failed(done)
    assert Session.objects.filter(user_id__isnull=False).count() == 0


def test_a_password_change_deletes_the_pending_logins_of_the_account(
    breach: FakeBreachService,
) -> None:
    """DAT-009: a pending record is deleted on password change."""
    rep = make_user("Reporter", prefix="rep", totp=True)
    password_step(rep)
    password_step(rep)
    assert PendingLogin.objects.filter(user_id=rep.pk).count() == 2
    client = signed_in_client(rep)
    assert change_password(client, shared_password(), new_password()).status_code == 302
    assert PendingLogin.objects.filter(user_id=rep.pk).count() == 0
