"""Phase 5 security tests of authentication, sessions and recovery (batch 2).

TC-004, TC-009, TC-016, TC-017, TC-027, TC-028, TC-030, TC-031, TC-039, TC-042, TC-047, TC-063,
TC-064, TC-065, TC-066, TC-070, TC-189, TC-219, TC-220 and TC-250. Each test tries what an
attacker would try against the control: the replayed cookie, the planted session key, the stolen
confirm token, the forged forwarded header, the code that is right but too late.

They need MariaDB, so they run in CI (CD-01) and are deselected locally with ``-m "not db"``.
Time-based cases freeze and advance the clock (the ``clock`` fixture); the concurrency case holds
two hashing requests at a gate, so nothing depends on timing. Every value is generated.
"""

from __future__ import annotations

import base64
import re
import string
import threading
import time
from collections.abc import Callable
from datetime import timedelta
from math import log2
from typing import Any

import pytest
import segno
from cryptography.fernet import Fernet, InvalidToken
from django.db import connection, connections
from django.test import Client, RequestFactory

from accounts import backend, crypto, passwords, recovery, totp
from accounts.models import PendingLogin, RecoveryCode, User
from accounts_support import (
    code_at,
    csrf_token_of,
    current_code,
    make_user,
    new_client,
    new_password,
    post_with_csrf,
    secret_of,
    session_for,
    shared_hash,
    shared_password,
    signed_in_client,
    text,
    without_csrf,
    wrong_code,
)
from admin_support import (
    UPDATED,
    act,
    admin_client,
    confirm_token,
    confirm_url,
    make_admin,
    token_rows,
)
from audit.models import AuditLog
from items_support import ensure_levels, make_item, snapshot
from maintenance_support import run_command
from route_support import routes
from sessions_app.models import Session
from sessions_app.service import begin_session
from sessions_app.store import SessionStore

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
    pytest.mark.urls("urls_accounts"),
]

ENROL = "/account/mfa/enrol"
PASSWORD = "/account/password"
WRONG_RECOVERY = "q" * 16  # a well-formed recovery code that no account holds


@pytest.fixture(autouse=True)
def priority_levels(transactional_db: None) -> None:
    ensure_levels()


def body_of(response: Any) -> str:
    return str(response.content.decode())


def login(
    login_name: str, password: str, *, address: str | None = None, **extra: str
) -> tuple[Client, Any]:
    """POST /login with a fresh client; return ``(client, response)``."""
    client = new_client()
    meta = {"REMOTE_ADDR": address} if address else {}
    return client, client.post(
        "/login", {"login_name": login_name, "password": password, **extra}, **meta
    )


def failed(response: Any) -> bool:
    return bool(response.status_code == 200 and text("msg.login_failed") in body_of(response))


def password_step(user: User, *, address: str | None = None, **extra: str) -> tuple[Client, Any]:
    return login(user.login_name, shared_password(), address=address, **extra)


def submit_code(client: Client, code: str, *, address: str | None = None, **extra: str) -> Any:
    meta = {"REMOTE_ADDR": address} if address else {}
    return client.post("/login/code", {"code": code, **extra}, **meta)


def code_failed(response: Any) -> bool:
    return bool(response.status_code == 200 and text("msg.code_failed") in body_of(response))


def too_many(response: Any) -> bool:
    return bool(response.status_code == 429 and text("msg.too_many") in body_of(response))


def sessions_of(user: User) -> int:
    return Session.objects.filter(user_id=user.pk).count()


def change_password(client: Client, current: str, new: str) -> Any:
    return client.post(
        PASSWORD, {"current_password": current, "new_password": new, "new_password2": new}
    )


# --- TC-004 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-004")
def test_logout_replay_is_refused_on_every_route() -> None:
    rep = make_user("Reporter", prefix="rep")
    item = make_item(rep, title="Private title after logout")
    key = session_for(rep)
    client = signed_in_client(rep, key=key, enforce_csrf_checks=True)
    token = csrf_token_of(body_of(client.get("/items/")))
    out = post_with_csrf(client, "/logout", token)
    assert (out.status_code, out["Location"]) == (302, "/login?reason=logged_out")
    assert not Session.objects.filter(session_key=key).exists()

    before = snapshot(item)
    replay = new_client(raise_request_exception=False)
    replay.cookies["__Host-sessionid"] = key
    responses = [
        replay.get("/"),
        replay.get("/items/new"),
        replay.post("/logout"),
        replay.get(f"/items/{item.pk}/"),
        replay.post(f"/items/{item.pk}/priority", {"priority": "High", "version": "1"}),
    ]
    for response in responses:
        assert response.status_code == 302, response.request["PATH_INFO"]
        assert response["Location"].startswith("/login")
        assert item.title not in body_of(response)
    htmx = replay.get("/", HTTP_HX_REQUEST="true")
    assert htmx.status_code == 401 and htmx["HX-Redirect"].startswith("/login")
    assert snapshot(item) == before
    assert not Session.objects.filter(session_key=key).exists()  # the replay did not revive it


# --- TC-009 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-009")
def test_stored_hashes_name_argon2id_with_the_adr_002_parameters(breach: Any) -> None:
    password = new_password()
    first, second = make_user(prefix="h1"), make_user(prefix="h2")
    for user in (first, second):  # the real route: change the password to the same value P
        client = signed_in_client(user)
        assert change_password(client, shared_password(), password).status_code == 302
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id, password_hash FROM user_account WHERE id IN (%s, %s) ORDER BY id",
            [first.pk, second.pk],
        )
        rows = cursor.fetchall()
        cursor.execute("SELECT * FROM user_account")
        dump = " ".join(str(value) for row in cursor.fetchall() for value in row)
    hashes = [str(row[1]) for row in rows]
    assert len(hashes) == 2 and hashes[0] != hashes[1]
    assert password not in dump and password not in "".join(hashes)
    for stored in hashes:
        found = re.match(r"^argon2\$argon2id\$v=19\$m=(\d+),t=(\d+),p=(\d+)\$", stored)
        assert found is not None, stored[:30]
        memory, iterations, parallelism = (int(g) for g in found.groups())
        assert memory >= 19456 and iterations >= 2 and parallelism >= 1


# --- TC-016 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-016")
def test_three_simultaneous_logins_two_hash_and_the_third_is_429(
    monkeypatch: pytest.MonkeyPatch, settings: Any, tmp_path: Any
) -> None:
    """Two logins are held inside their hash slot at a gate; the third arrives while both are
    held and must be refused at once, not queued."""
    settings.TRACKER_SLOT_DIR = str(tmp_path)
    users = [make_user(prefix=f"par{n}") for n in range(3)]
    shared_hash()
    new_client().get("/login")  # warms the template cache: the 429 is timed against 100 ms
    inside = threading.Semaphore(0)
    release = threading.Event()
    real = passwords.normalise

    def held(password: str) -> str:
        inside.release()
        assert release.wait(timeout=30), "the gate was never opened"
        return real(password)

    monkeypatch.setattr(passwords, "normalise", held)
    results: dict[int, Any] = {}

    def attempt(number: int) -> None:
        try:
            results[number] = login(users[number].login_name, shared_password())[1]
        finally:
            connections.close_all()

    threads = [threading.Thread(target=attempt, args=(n,)) for n in (0, 1)]
    for thread in threads:
        thread.start()
    try:
        assert inside.acquire(timeout=20) and inside.acquire(timeout=20), "two logins must hash"
        started = time.perf_counter()
        third = login(users[2].login_name, shared_password())[1]
        elapsed = time.perf_counter() - started
        assert all(thread.is_alive() for thread in threads)  # both are still holding a slot
    finally:
        release.set()
        for thread in threads:
            thread.join(timeout=30)
    assert third.status_code == 429 and text("msg.too_many") in body_of(third)
    assert third["Retry-After"]
    assert elapsed < 0.1, f"the 429 took {elapsed * 1000:.0f} ms"  # TC-016: under 100 ms
    assert [results[0].status_code, results[1].status_code] == [302, 302]
    assert sessions_of(users[2]) == 0


# --- TC-017 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-017")
def test_a_totp_account_has_no_privileged_session_after_the_password_step() -> None:
    admin = make_admin()
    client, response = password_step(admin)
    assert (response.status_code, response["Location"]) == (302, "/login/code")
    assert sessions_of(admin) == 0
    users = list(User.objects.order_by("pk").values_list("pk", "role", "is_enabled"))
    forged = new_client(raise_request_exception=False)  # the pending token used as a session key
    forged.cookies["__Host-sessionid"] = client.cookies["__Host-pendinglogin"].value
    for visitor in (client, forged):
        for path in ("/", "/manage/users/", "/manage/audit"):
            answer = visitor.get(path)
            assert answer.status_code == 302 and answer["Location"].startswith("/login"), path
        made = visitor.post(
            "/manage/users/new",
            {"form_token": "x" * 43, "login_name": "pwn", "display_name": "P", "role": "Admin"},
        )
        assert made.status_code == 302 and made["Location"].startswith("/login")
    assert list(User.objects.order_by("pk").values_list("pk", "role", "is_enabled")) == users
    assert sessions_of(admin) == 0


# --- TC-027 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-027")
def test_a_wrong_recovery_code_costs_at_most_two_hmacs(
    monkeypatch: pytest.MonkeyPatch, settings: Any
) -> None:
    calls: list[str] = []
    real = recovery.compute_hmac

    def counting(key: str, code: str) -> bytes:
        calls.append(key)
        return real(key, code)

    monkeypatch.setattr(recovery, "compute_hmac", counting)
    base = settings.TRACKER_RECOVERY_KEYS[0]
    for keyset in ((base,), (base, "fallback-" + base), (base, "second-" + base, "third-" + base)):
        settings.TRACKER_RECOVERY_KEYS = keyset
        with_codes = make_user(prefix="ten", totp=True)
        without = make_user(prefix="none", totp=True)
        recovery.issue(with_codes)
        assert RecoveryCode.objects.filter(user_id=with_codes.pk).count() == 10
        counts = []
        for user in (with_codes, without):
            client, step = password_step(user)
            assert step.status_code == 302
            calls.clear()
            assert code_failed(submit_code(client, WRONG_RECOVERY))
            counts.append(len(calls))
        assert counts[0] == counts[1] == min(len(keyset), 2), (len(keyset), counts)
        assert counts[0] <= 2


# --- TC-028 and TC-219 -------------------------------------------------------------------------


def _lock_boundary(clock: Any, wrong: Callable[[User, Any], str]) -> None:
    """Five wrong second-step codes lock the account for 15 minutes, to the second."""
    rep = make_user("Reporter", prefix="lock", totp=True)
    secret = secret_of(rep)
    recovery.issue(rep)
    last = None
    for _ in range(5):
        last, step = password_step(rep)
        assert step.status_code == 302
        assert code_failed(submit_code(last, wrong(rep, clock)))
    rep.refresh_from_db()
    assert rep.failed_login_count == 5 and rep.locked_until == clock() + timedelta(minutes=15)
    # The attacker holds a pending record and now knows the right code: a locked account refuses.
    assert code_failed(submit_code(last, current_code(secret, clock)))
    assert sessions_of(rep) == 0

    clock.advance(minutes=14, seconds=59)
    _, locked = password_step(rep)  # the correct password at 14 min 59 s
    assert failed(locked)
    stale = submit_code(last, current_code(secret, clock))  # the pending record has expired
    assert stale.status_code == 302 and stale["Location"].startswith("/login")
    assert sessions_of(rep) == 0

    clock.advance(seconds=2)  # 15 min 01 s
    fresh, step = password_step(rep)
    assert step.status_code == 302
    done = submit_code(fresh, current_code(secret, clock))
    assert (done.status_code, done["Location"]) == (302, "/")
    assert sessions_of(rep) == 1


def _address_throttle(clock: Any, wrong: Callable[[User, Any], str]) -> None:
    """Ten failures from one address within five minutes block it for 15 minutes."""
    x_address, y_address = "203.0.113.41", "203.0.113.42"
    accounts = [make_user("Reporter", prefix=f"thr{n}", totp=True) for n in range(12)]

    def fail_once(user: User, address: str) -> None:
        client, step = password_step(user, address=address)
        assert step.status_code == 302
        assert code_failed(submit_code(client, wrong(user, clock), address=address))

    for number in range(10):  # ten accounts, one wrong code each, within 4 min 57 s
        fail_once(accounts[number], x_address)
        if number < 9:
            clock.advance(seconds=33)
    _, eleventh = password_step(accounts[10], address=x_address)
    assert too_many(eleventh)
    clock.advance(minutes=14, seconds=59)
    assert too_many(password_step(accounts[10], address=x_address)[1])
    clock.advance(seconds=2)
    assert not too_many(password_step(accounts[10], address=x_address)[1])  # 15 min 01 s

    # Y: nine failures, the tenth 5 min 01 s after the first (the first has left the window).
    for number in range(9):
        fail_once(accounts[number], y_address)
        if number < 8:
            clock.advance(seconds=33)
    clock.advance(seconds=37)  # 301 s after the first
    fail_once(accounts[9], y_address)
    answer = password_step(accounts[11], address=y_address)[1]
    assert not too_many(answer) and answer.status_code == 302


def _wrong_totp(user: User, clock: Any) -> str:
    return wrong_code(secret_of(user), clock)


def _wrong_recovery(user: User, clock: Any) -> str:
    return WRONG_RECOVERY


@pytest.mark.tc("TC-028")
def test_wrong_totp_codes_lock_and_throttle_at_the_boundaries(clock: Any) -> None:
    _lock_boundary(clock, _wrong_totp)
    clock.advance(hours=1)
    _address_throttle(clock, _wrong_totp)


@pytest.mark.tc("TC-219")
def test_wrong_recovery_codes_lock_and_throttle_at_the_boundaries(clock: Any) -> None:
    _lock_boundary(clock, _wrong_recovery)
    clock.advance(hours=1)
    _address_throttle(clock, _wrong_recovery)


# --- TC-024 and TC-026: the same second-step code submitted at the same time (ST-006) -----------


def _two_code_submissions(
    first: Client, second: Client, code: str, *, gate: threading.Barrier
) -> list[Any]:
    """Submit ``code`` from two pending logins in two threads. ``gate`` is the barrier that the
    patched check waits at, so both requests have passed the check before either one writes."""
    results: dict[int, Any] = {}

    def submit(number: int, client: Client) -> None:
        try:
            results[number] = submit_code(client, code)
        finally:
            connections.close_all()

    threads = [
        threading.Thread(target=submit, args=(number, client))
        for number, client in enumerate((first, second))
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert not any(thread.is_alive() for thread in threads), "a submission never finished"
    assert gate.n_waiting == 0 and not gate.broken, "the two checks did not run together"
    return [results[0], results[1]]


def _exactly_one_session(user: User, answers: list[Any]) -> None:
    winners = [a for a in answers if (a.status_code, a.get("Location")) == (302, "/")]
    losers = [a for a in answers if code_failed(a)]
    assert len(winners) == 1 and len(losers) == 1, [a.status_code for a in answers]
    assert sessions_of(user) == 1  # one session, not two
    user.refresh_from_db()
    assert user.failed_login_count == 1  # the loser counts as a failure (SEC-070)


@pytest.mark.tc("TC-024")
def test_one_totp_code_submitted_twice_at_once_opens_exactly_one_session(
    clock: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both requests verify the code before either one stores its step; the conditional update
    of ``accept_step`` lets one win and the other gets ``msg.code_failed``. The race is held by a
    barrier inside the check, so no timing is involved."""
    rep = make_user("Reporter", prefix="race", totp=True)
    code = current_code(secret_of(rep), clock)
    first, second = password_step(rep)[0], password_step(rep)[0]
    gate = threading.Barrier(2, timeout=30)
    real = totp.verify

    def verified_together(*args: Any) -> Any:
        step = real(*args)
        gate.wait()
        return step

    monkeypatch.setattr(totp, "verify", verified_together)
    answers = _two_code_submissions(first, second, code, gate=gate)
    _exactly_one_session(rep, answers)


@pytest.mark.tc("TC-026")
def test_one_recovery_code_submitted_twice_at_once_opens_exactly_one_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both requests compute the keyed hash of the code before either one marks it used; the
    conditional update of ``verify_and_use`` marks it once. Held by a barrier, as above."""
    rep = make_user("Reporter", prefix="racer", totp=True)
    code = recovery.issue(rep)[0]
    first, second = password_step(rep)[0], password_step(rep)[0]
    gate = threading.Barrier(2, timeout=30)
    real = recovery.compute_hmac

    def computed_together(key: str, value: str) -> bytes:
        digest = real(key, value)
        gate.wait()
        return digest

    monkeypatch.setattr(recovery, "compute_hmac", computed_together)
    answers = _two_code_submissions(first, second, code, gate=gate)
    _exactly_one_session(rep, answers)
    assert RecoveryCode.objects.filter(user_id=rep.pk, used_at__isnull=False).count() == 1


# --- TC-220 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-220")
def test_the_address_counting_window_is_five_minutes(
    clock: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    x_address, y_address = "203.0.113.51", "203.0.113.52"
    users = [make_user("Reporter", prefix=f"win{n}") for n in range(11)]
    wrong = "wrong-" + shared_password()
    for number in range(9):  # nine wrong passwords within 4 minutes
        assert failed(login(users[number].login_name, wrong, address=x_address)[1])
        clock.advance(seconds=30)
    clock.advance(seconds=61 - 30)  # the tenth is 5 min 01 s after the first
    assert failed(login(users[9].login_name, wrong, address=x_address)[1])
    ok = login(users[10].login_name, shared_password(), address=x_address)[1]
    assert (ok.status_code, ok["Location"]) == (302, "/")  # nine failures remain in the window

    clock.advance(hours=1)
    for number in range(10):  # Y: ten wrong passwords within 4 min 57 s
        assert failed(login(users[number].login_name, wrong, address=y_address)[1])
        if number < 9:
            clock.advance(seconds=33)
    verified: list[Any] = []
    real = backend.verify_password
    monkeypatch.setattr(backend, "verify_password", lambda *a: (verified.append(a), real(*a))[1])
    blocked = login(users[10].login_name, shared_password(), address=y_address)[1]
    assert too_many(blocked)
    assert verified == []  # Argon2id was not called
    forged = new_client()
    forged_try = forged.post(
        "/login",
        {"login_name": users[10].login_name, "password": shared_password()},
        REMOTE_ADDR=y_address,
        HTTP_X_FORWARDED_FOR="198.51.100.77",
    )
    assert too_many(forged_try) and verified == []  # a forged forwarded header does not help


# --- TC-030 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-030")
def test_an_mfa_reset_audits_one_entry_and_own_account_requests_are_refused() -> None:
    adm, other_admin = make_admin(), make_admin("adm2")
    rep = make_user("Reporter", prefix="rep", totp=True)
    recovery.issue(rep)
    client = admin_client(adm)
    done = act(client, rep, "reset-mfa", confirm_token(client, rep, "reset-mfa"))
    assert (done.status_code, done["Location"]) == (302, UPDATED)
    entries = list(AuditLog.objects.filter(action="mfa_reset"))
    assert len(entries) == 1
    assert (entries[0].actor_user_id, entries[0].target_id) == (adm.pk, rep.pk)
    rep.refresh_from_db()
    assert rep.totp_secret_enc is None and RecoveryCode.objects.filter(user_id=rep.pk).count() == 0

    # Own account, by POST and by the confirmation page; a token minted for another account is no
    # help either, and it is not used up by the refusals.
    stolen = confirm_token(client, rep, "reset-password")
    tokens = token_rows(adm)
    before = (adm.password, adm.totp_secret_enc, Session.objects.filter(user_id=adm.pk).count())
    denied = AuditLog.objects.filter(action="access_denied", target_id=adm.pk).count()
    refused = [
        client.get(confirm_url(adm, "reset-mfa")),
        client.get(confirm_url(adm, "reset-password")),
        act(client, adm, "reset-mfa", stolen),
        act(client, adm, "reset-password", stolen),
        act(client, adm, "reset-mfa", None),
    ]
    assert [r.status_code for r in refused] == [403] * 5
    assert all('id="temp-password"' not in body_of(r) for r in refused)
    adm.refresh_from_db()
    assert (adm.password, adm.totp_secret_enc, sessions_of(adm)) == before
    assert token_rows(adm) == tokens  # no confirm token was issued
    now = AuditLog.objects.filter(action="access_denied", target_id=adm.pk).count()
    assert now == denied + 5
    assert AuditLog.objects.filter(action="mfa_reset").count() == 1
    # The token still works for the account it was minted for, once.
    assert act(client, rep, "reset-password", stolen).status_code == 200
    assert act(client, rep, "reset-password", stolen).status_code == 409
    assert other_admin.pk != adm.pk


# --- TC-031 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-031")
def test_an_mfa_reset_by_an_admin_or_the_operator_ends_the_sessions() -> None:
    adm = make_admin()
    rep = make_user("Reporter", prefix="rep", totp=True)
    key = session_for(rep)
    holder = signed_in_client(rep, key=key, raise_request_exception=False)
    assert holder.get("/items/").status_code == 200
    client = admin_client(adm)
    assert act(client, rep, "reset-mfa", confirm_token(client, rep, "reset-mfa")).status_code == 302
    answer = holder.get("/items/")
    assert answer.status_code == 302 and answer["Location"].startswith("/login")
    assert not Session.objects.filter(user_id=rep.pk).exists()

    # The same by the operator command, after the account has an authenticator app again.
    User.objects.filter(pk=rep.pk).update(totp_secret_enc=crypto.encrypt(totp.new_secret()))
    second = session_for(rep)
    holder = signed_in_client(rep, key=second, raise_request_exception=False)
    assert holder.get("/items/").status_code == 200
    code, _, err = run_command("reset_mfa", rep.login_name, app="opsmgmt")
    assert code == 0 and err == ""
    answer = holder.get("/items/")
    assert answer.status_code == 302 and answer["Location"].startswith("/login")
    assert not Session.objects.filter(user_id=rep.pk).exists()
    assert AuditLog.objects.filter(action="mfa_reset_operator").count() == 1


# --- TC-039 (VD-04) ----------------------------------------------------------------------------


@pytest.mark.tc("TC-039")
def test_five_wrong_current_passwords_leave_the_hash_unchanged(clock: Any, breach: Any) -> None:
    """VD-04, CD-05: five wrong current passwords lock the account for 15 minutes; the hash is
    unchanged and the old password signs in again once the lock has lapsed."""
    rep = make_user("Reporter", prefix="rep")
    before = rep.password
    owner = signed_in_client(rep)
    hijacked = signed_in_client(rep, key=session_for(rep))
    chosen = new_password()
    for number in range(5):
        client = (owner, hijacked)[number % 2]
        response = change_password(client, f"wrong{number}-" + shared_password(), chosen)
        assert response.status_code == 200 and text("msg.pw_current_wrong") in body_of(response)
    rep.refresh_from_db()
    assert rep.password == before
    assert rep.failed_login_count == 5 and rep.locked_until == clock() + timedelta(minutes=15)

    # Locked: even the right current password is refused and changes nothing.
    refused = change_password(hijacked, shared_password(), chosen)
    assert refused.status_code == 429 and text("msg.too_many") in body_of(refused)
    rep.refresh_from_db()
    assert rep.password == before
    assert failed(login(rep.login_name, shared_password())[1])  # the old password, during the lock
    clock.advance(minutes=14, seconds=59)
    assert failed(login(rep.login_name, shared_password())[1])
    clock.advance(seconds=2)
    signed = login(rep.login_name, shared_password())[1]
    assert (signed.status_code, signed["Location"]) == (302, "/")  # signs in again
    assert login(rep.login_name, chosen)[1].status_code == 200  # the attacker's value never took


# --- TC-042 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-042")
def test_a_disabled_totp_account_is_refused_with_the_generic_message(clock: Any) -> None:
    disabled = make_user("Reporter", prefix="off", totp=True, is_enabled=False)
    secret = secret_of(disabled)
    client, response = password_step(disabled)
    assert failed(response) and "__Host-pendinglogin" not in client.cookies
    assert PendingLogin.objects.filter(user_id=disabled.pk).count() == 0
    wrong = login(disabled.login_name, "wrong-" + shared_password())[1]
    assert without_csrf(body_of(response)) == without_csrf(body_of(wrong))  # the same text
    code_step = submit_code(client, current_code(secret, clock))
    assert code_step.status_code == 302 and code_step["Location"].startswith("/login")
    assert sessions_of(disabled) == 0

    # Disabled between the password step and the code step: the record goes, no session opens.
    live = make_user("Reporter", prefix="live", totp=True)
    pending, step = password_step(live)
    assert step.status_code == 302
    User.objects.filter(pk=live.pk).update(is_enabled=False)
    late = submit_code(pending, current_code(secret_of(live), clock))
    assert (late.status_code, late["Location"]) == (302, "/login")
    assert sessions_of(live) == 0 and PendingLogin.objects.filter(user_id=live.pk).count() == 0


# --- TC-047 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-047")
def test_an_attacker_cannot_keep_a_victim_locked_after_an_unlock() -> None:
    x_address, y_address = "203.0.113.61", "203.0.113.62"
    victim = make_user("Reporter", prefix="victim")
    others = [make_user("Reporter", prefix=f"oth{n}") for n in range(6)]
    wrong = "wrong-" + shared_password()
    for _ in range(5):
        assert failed(login(victim.login_name, wrong, address=x_address)[1])
    victim.refresh_from_db()
    assert victim.failed_login_count == 5 and victim.locked_until is not None
    assert failed(login(victim.login_name, shared_password(), address=y_address)[1])  # locked
    for other in others[:5]:  # five more from X: ten in all
        assert failed(login(other.login_name, wrong, address=x_address)[1])
    assert too_many(login(others[5].login_name, shared_password(), address=x_address)[1])

    thief = make_user("Reporter", prefix="thief")
    refused = signed_in_client(thief, raise_request_exception=False).post(
        f"/manage/users/{victim.pk}/unlock"
    )
    assert refused.status_code == 403
    victim.refresh_from_db()
    assert victim.locked_until is not None  # a user without rights cannot unlock

    admin = make_admin()
    unlocked = admin_client(admin).post(f"/manage/users/{victim.pk}/unlock")
    assert (unlocked.status_code, unlocked["Location"]) == (302, UPDATED)
    victim.refresh_from_db()
    assert (victim.failed_login_count, victim.locked_until) == (0, None)
    signed = login(victim.login_name, shared_password(), address=y_address)[1]
    assert (signed.status_code, signed["Location"]) == (302, "/")  # at once, from another address
    assert too_many(login(others[5].login_name, shared_password(), address=x_address)[1])


# --- TC-063 and TC-064 -------------------------------------------------------------------------


@pytest.mark.tc("TC-063")
def test_the_session_idles_out_after_30_minutes(clock: Any) -> None:
    rep = make_user("Reporter", prefix="idle")
    item = make_item(rep, title="Idle session item")
    key = session_for(rep)
    client = signed_in_client(rep, key=key, raise_request_exception=False)
    clock.advance(minutes=29, seconds=59)
    assert client.get("/items/").status_code == 200  # inside the limit, and it extends
    clock.advance(minutes=29, seconds=59)
    assert client.get("/items/").status_code == 200  # 29 min 59 s since the last request again
    clock.advance(minutes=30, seconds=1)
    late = client.get("/items/")
    assert late.status_code == 302 and late["Location"].startswith("/login")
    assert item.title not in body_of(late)
    thief = signed_in_client(rep, key=key, raise_request_exception=False)
    assert thief.get("/items/").status_code == 302  # the same old cookie from elsewhere
    assert not Session.objects.filter(session_key=key, expire_date__gt=clock()).exists()


@pytest.mark.tc("TC-064")
def test_the_session_ends_12_hours_after_login_though_active(
    clock: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sessions_app.middleware._now", clock.epoch)
    rep = make_user("Reporter", prefix="long")
    store = SessionStore()
    store.create()
    store["uid"] = int(rep.pk)
    store["login_at"] = int(clock.epoch())
    store.save()
    key = str(store.session_key)
    client = signed_in_client(rep, key=key, raise_request_exception=False)
    for _ in range(71):  # a request every 10 minutes up to 11 h 50 min
        clock.advance(minutes=10)
        assert client.get("/items/").status_code == 200
    clock.advance(minutes=9)  # 11 h 59 min
    assert client.get("/items/").status_code == 200
    clock.advance(minutes=1, seconds=1)  # 12 h 00 min 01 s, one minute after the last request
    late = client.get("/items/")
    assert late.status_code == 302 and late["Location"].startswith("/login")
    assert not Session.objects.filter(session_key=key).exists()


# --- TC-065 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-065")
def test_the_session_key_changes_at_login_with_and_without_totp(clock: Any) -> None:
    for with_totp in (False, True):
        user = make_user("Reporter", prefix="fix", totp=with_totp)
        client = new_client(raise_request_exception=False)
        assert client.get("/login").status_code == 200
        planted = client.cookies["__Host-sessionid"].value  # the key an attacker planted
        assert Session.objects.filter(session_key=planted).exists()
        attacker = new_client(raise_request_exception=False)
        attacker.cookies["__Host-sessionid"] = planted
        step = client.post("/login", {"login_name": user.login_name, "password": shared_password()})
        assert step.status_code == 302
        if with_totp:  # the password step alone gives the planted key nothing
            assert attacker.get("/items/").status_code == 302
            done = submit_code(client, current_code(secret_of(user), clock))
            assert done.status_code == 302
        assert client.cookies["__Host-sessionid"].value != planted
        assert not Session.objects.filter(session_key=planted).exists()
        refused = attacker.get("/items/")
        assert refused.status_code == 302 and refused["Location"].startswith("/login")
        assert sessions_of(user) == 1


# --- TC-066 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-066")
def test_1000_session_keys_are_distinct_and_long() -> None:
    rep = make_user("Reporter", prefix="keys")
    alphabet = set(string.ascii_lowercase + string.digits)
    keys: list[str] = []
    for _ in range(1000):  # the session step of every login: begin_session on a new session
        request = RequestFactory().post("/login")
        request.session = SessionStore()  # type: ignore[attr-defined]
        request.session.create()  # type: ignore[attr-defined]
        begin_session(request, rep)
        keys.append(str(request.session.session_key))  # type: ignore[attr-defined]
    for _ in range(3):  # and a few real logins
        client, response = password_step(rep)
        assert response.status_code == 302
        keys.append(client.cookies["__Host-sessionid"].value)
    assert len(set(keys)) == len(keys) == 1003
    for key in keys:
        assert len(key) >= 32 and set(key) <= alphabet
        assert len(key) * log2(len(alphabet)) >= 128


# --- TC-070 ------------------------------------------------------------------------------------

UNSAFE_NEXT = [
    "//evil.example",
    "/\\evil.example",
    "https://evil.example",
    "/a\\b",
    "/items/\x01x",
    "/no-such-path",
    "/login",
    "/logout",
    "/" + "a" * 200,  # 201 characters
]


@pytest.mark.tc("TC-070")
def test_every_unsafe_next_value_redirects_home_after_login_and_the_code_step(clock: Any) -> None:
    plain = make_user("Reporter", prefix="next")
    mfa = make_user("Reporter", prefix="nextmfa", totp=True)
    secret = secret_of(mfa)
    for value in UNSAFE_NEXT:
        _, response = password_step(plain, next=value)
        assert (response.status_code, response["Location"]) == (302, "/"), repr(value)
        client, step = password_step(mfa, next=value)
        assert (step.status_code, step["Location"]) == (302, "/login/code"), repr(value)
        done = submit_code(client, current_code(secret, clock), next=value)
        assert (done.status_code, done["Location"]) == (302, "/"), repr(value)
        clock.advance(seconds=30)  # the next TOTP step: a used code cannot be used again
    _, response = password_step(plain, next="/items/")
    assert (response.status_code, response["Location"]) == (302, "/items/")
    client, step = password_step(mfa, next="/items/")
    assert step["Location"] == "/login/code?next=%2Fitems%2F"
    done = submit_code(client, current_code(secret, clock), next="/items/")
    assert (done.status_code, done["Location"]) == (302, "/items/")


# --- TC-189 ------------------------------------------------------------------------------------


def _dump() -> bytes:
    """Every column of every account row as bytes, as a database dump would hold it."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT * FROM user_account")
        rows = cursor.fetchall()
    parts: list[bytes] = []
    for row in rows:
        for value in row:
            parts.append(
                bytes(value) if isinstance(value, bytes | memoryview) else str(value).encode()
            )
    return b"\n".join(parts)


@pytest.mark.tc("TC-189")
def test_totp_secrets_are_encrypted_and_rotation_keeps_codes_working(
    settings: Any, clock: Any
) -> None:
    old = settings.TRACKER_ENCRYPTION_KEYS[0]
    rep = make_user("Reporter", prefix="enc", totp=True)
    secret = secret_of(rep)
    raw = base64.b32decode(secret + "=" * (-len(secret) % 8))
    for needle in (secret.encode(), secret.lower().encode(), raw):
        assert needle not in _dump()
    token_before = bytes(User.objects.get(pk=rep.pk).totp_secret_enc or b"")

    new = Fernet.generate_key().decode()
    settings.TRACKER_ENCRYPTION_KEYS = (new, old)
    code, out, err = run_command("rotate_totp_keys", app="opsmgmt")
    assert code == 0 and err == "" and secret not in out
    token_after = bytes(User.objects.get(pk=rep.pk).totp_secret_enc or b"")
    assert token_after != token_before
    rotations = list(AuditLog.objects.filter(action="totp_key_rotate"))
    assert len(rotations) == 1 and rotations[0].actor_type == "operator"
    for needle in (secret.encode(), secret.lower().encode(), raw):
        assert needle not in _dump()

    settings.TRACKER_ENCRYPTION_KEYS = (old,)  # the old key alone no longer opens the token
    with pytest.raises(InvalidToken):
        crypto.decrypt(token_after)
    settings.TRACKER_ENCRYPTION_KEYS = (new,)  # the old key is removed, the code is accepted
    client, step = password_step(rep)
    assert step.status_code == 302
    assert submit_code(client, code_at(secret, totp.step_at(clock.epoch()))).status_code == 302


# --- TC-250 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-250")
def test_the_enrolment_page_has_one_inline_svg_whose_qr_matches_the_secret() -> None:
    rep = make_user("Reporter", prefix="enrol")
    client = signed_in_client(rep, raise_request_exception=False)
    assert client.post(ENROL, {"step": "start"}).status_code == 302
    response = client.get(ENROL)
    page = body_of(response)
    assert response.status_code == 200 and response["Cache-Control"] == "no-store"
    svgs = re.findall(r"<svg\b.*?</svg>", page, re.S)
    assert len(svgs) == 1 and page.count("<svg") == 1
    assert 'role="img"' in svgs[0] and "<title" in svgs[0]
    # The page has no inline style, no inline script, no data: URL and no image element. (The
    # layout links its stylesheet and one script file by URL, which is not inline.)
    assert not re.search(r"(?i)\bstyle\s*=", page) and "<style" not in page
    assert "data:" not in page and "<img" not in page
    for attributes, inner in re.findall(r"<script\b([^>]*)>(.*?)</script>", page, re.S):
        assert "src=" in attributes and inner.strip() == ""

    shown = re.search(r'id="id_secret" value="([^"]+)"', page)
    assert shown is not None
    secret = shown.group(1).replace(" ", "")
    assert crypto.decrypt(User.objects.get(pk=rep.pk).totp_pending_enc or b"") == secret
    matrix = segno.make(
        totp.provisioning_uri(secret, rep.login_name), error="m", micro=False
    ).matrix
    border = totp.QR_BORDER
    expected = {
        (column + border, row + border)
        for row, cells in enumerate(matrix)
        for column, dark in enumerate(cells)
        if dark
    }
    path = re.search(r'<path d="([^"]+)"', svgs[0])
    assert path is not None
    drawn: set[tuple[int, int]] = set()
    for x, y, length in re.findall(r"M(\d+),(\d+)h(\d+)v1h-\d+z", path.group(1)):
        drawn |= {(int(x) + step, int(y)) for step in range(int(length))}
    assert drawn == expected  # the QR code shows the secret that is written beside it
    assert f'viewBox="0 0 {len(matrix) + 2 * border} {len(matrix) + 2 * border}"' in svgs[0]

    for url in ("/account/mfa/qr", "/account/mfa/qr.svg", "/account/mfa/enrol.svg"):
        assert client.get(url).status_code == 404, url
    served = [route for _, route in routes() if re.search(r"(?i)qr|svg|png|jpe?g|gif|image", route)]
    assert served == []  # no URL pattern serves an image of the secret
