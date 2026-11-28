"""INC-05 tests: the Admin user list, the create form and the role change (API-022 to API-024).

TC-033, TC-034, TC-046, TC-055, TC-056, TC-127, TC-228, TC-229, TC-237, TC-260, TC-263, TC-268,
TC-322 and TC-334 are the planned cases; the other tests have no TC. They need MariaDB, so they
run in CI (CD-01) and are deselected locally with ``-m "not db"``. The tests of the forms alone
(no database) are in ``test_usermgmt_forms.py`` and run locally. Every value is generated.

TC-127 also names API-027 (password reset, INC-06); this file checks both halves. A signed-in
Admin needs TOTP, otherwise the forced-enrolment middleware redirects every request (REQ-049),
so ``make_admin`` enrols the test account.
"""

from __future__ import annotations

import functools
import re
import threading
import time
from datetime import timedelta
from typing import Any

import pytest
from django.db import connections
from django.test import Client
from django.utils import timezone

from accounts.models import User
from accounts.passwords import verify_password
from accounts.slots import SlotsBusy
from accounts_support import (
    csrf_token_of,
    make_user,
    new_client,
    post_with_csrf,
    session_for,
    signed_in_client,
    text,
)
from admin_support import act, confirm_token
from audit.models import AuditLog
from sessions_app.models import ActionToken, Session
from tracker.errors import conflict_messages

NEW = "/manage/users/new"
LIST = "/manage/users/"
TOKEN_FIELD = re.compile(r'name="form_token" value="([^"]*)"')
TEMP_PASSWORD = re.compile(r'id="temp-password">([^<]+)<')

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
    pytest.mark.urls("urls_accounts"),
]


def make_admin(prefix: str = "adm", **extra: Any) -> User:
    return make_user("Admin", prefix=prefix, totp=True, **extra)


def admin_client(admin: User, **kwargs: Any) -> Client:
    return signed_in_client(admin, raise_request_exception=False, **kwargs)


def form_token(client: Client) -> str:
    """GET the create form and return its ``form_token`` (a new one replaces the old)."""
    page = client.get(NEW)
    assert page.status_code == 200
    match = TOKEN_FIELD.search(page.content.decode())
    assert match is not None and match.group(1)
    return match.group(1)


def create(client: Client, token: str, **fields: str) -> Any:
    data = {"login_name": "x", "display_name": "Display", "role": "Reporter", **fields}
    return client.post(NEW, {"form_token": token, **data})


def shown_password(response: Any) -> str:
    match = TEMP_PASSWORD.search(response.content.decode())
    assert match is not None, "the temporary password page was not shown"
    return match.group(1)


def token_rows(admin: User) -> int:
    return ActionToken.objects.filter(user_id=admin.pk, purpose="new_user").count()


def audit_count(action: str | None = None) -> int:
    rows = AuditLog.objects.all() if action is None else AuditLog.objects.filter(action=action)
    return rows.count()


def run_in_parallel(jobs: list[Any]) -> list[Any]:
    """Run each job in its own thread at the same moment; return their results in order."""
    barrier = threading.Barrier(len(jobs))
    results: list[Any] = [None] * len(jobs)

    def work(index: int) -> None:
        try:
            barrier.wait(timeout=10)
            results[index] = jobs[index]()
        finally:
            connections.close_all()

    threads = [threading.Thread(target=work, args=(i,)) for i in range(len(jobs))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return results


# --- the planned cases ----------------------------------------------------------------------


@pytest.mark.tc("TC-033")
def test_admin_creates_an_account_and_sees_the_temporary_password() -> None:
    admin = make_admin()
    client = admin_client(admin)
    token = form_token(client)
    before = timezone.now()
    response = create(client, token, login_name="new.triager", display_name="Tri A", role="Triager")
    assert response.status_code == 200
    created = User.objects.get(login_name="new.triager")
    assert (created.role, created.is_enabled, created.must_change_password) == (
        "Triager",
        True,
        True,
    )
    assert created.display_name == "Tri A"
    # 24 hours of validity (REQ-064), stored as a hash only (SEC-013).
    assert created.temp_password_expires_at is not None
    assert (
        timedelta(hours=23, minutes=59)
        < created.temp_password_expires_at - before
        < timedelta(hours=24, minutes=1)
    )
    password = shown_password(response)
    assert len(password) == 16 and password.isalnum()
    assert created.password is not None and password not in created.password
    assert verify_password(password, created.password)[0] is True
    body = response.content.decode()
    assert text("msg.temp_once") in body and "Valid for 24 hours." in body
    assert response["Cache-Control"] == "no-store"
    entries = AuditLog.objects.filter(action="user_create")
    assert [(e.actor_user_id, e.target_type, e.target_id) for e in entries] == [
        (admin.pk, "user", created.pk)
    ]
    assert entries[0].detail is None and password not in str(list(entries.values()))


@pytest.mark.tc("TC-034", "TC-036")
def test_the_create_form_has_no_password_field_and_the_password_is_shown_once() -> None:
    admin = make_admin()
    client = admin_client(admin)
    page = client.get(NEW)
    body = page.content.decode()
    assert 'type="password"' not in body and not re.search(r'name="[^"]*password[^"]*"', body)
    token = TOKEN_FIELD.search(body)
    assert token is not None
    chosen = "Chosen-By-Admin-1"
    response = create(
        client, token.group(1), login_name="no.choice", display_name="No Choice", password=chosen
    )
    assert response.status_code == 200
    temporary = shown_password(response)
    assert temporary != chosen
    created = User.objects.get(login_name="no.choice")
    assert created.password is not None
    assert verify_password(chosen, created.password)[0] is False
    assert verify_password(temporary, created.password)[0] is True
    # The extra field did not log in; the account has no session and the login is refused.
    refused = new_client().post("/login", {"login_name": "no.choice", "password": chosen})
    assert text("msg.login_failed") in refused.content.decode()
    assert not Session.objects.filter(user_id=created.pk).exists()
    # No later response holds the temporary password.
    for path in (LIST, NEW):
        assert temporary not in client.get(path).content.decode()


@pytest.mark.tc("TC-046")
def test_two_admins_demoting_each_other_at_once_leave_one_enabled_admin() -> None:
    first = make_admin("adm")
    second = make_admin("adm2")
    client_first, client_second = admin_client(first), admin_client(second)
    results = run_in_parallel(
        [
            lambda: client_first.post(f"/manage/users/{second.pk}/role", {"role": "Reporter"}),
            lambda: client_second.post(f"/manage/users/{first.pk}/role", {"role": "Reporter"}),
        ]
    )
    assert sorted(r.status_code for r in results) == [302, 400]
    refused = next(r for r in results if r.status_code == 400)
    assert text("msg.last_admin") in refused.content.decode()
    remaining = list(User.objects.filter(role="Admin", is_enabled=True))
    assert len(remaining) == 1
    page = admin_client(remaining[0]).get(LIST)
    assert page.status_code == 200
    body = page.content.decode()
    assert (
        remaining[0].login_name in body and "<td>Admin</td>" in body and "<td>Enabled</td>" in body
    )
    assert audit_count("role_change") == 1  # the refused request wrote nothing


@pytest.mark.tc("TC-055")
def test_a_login_name_in_use_is_refused_ignoring_case() -> None:
    client = admin_client(make_admin())
    token = form_token(client)
    assert create(client, token, login_name="Alice", display_name="Alice A").status_code == 200
    assert User.objects.filter(login_name__iexact="alice").count() == 1
    for name in ("alice", "ALICE"):
        token = form_token(client)
        response = create(client, token, login_name=name, display_name="Alice B")
        assert response.status_code == 200
        assert "Login name already in use." in response.content.decode()
        assert 'id="temp-password"' not in response.content.decode()
        assert User.objects.filter(login_name__iexact="alice").count() == 1


LOGIN_NAME_CASES = [
    pytest.param("ab", False, id="a-2-characters"),
    pytest.param("abc", True, id="b-3-characters"),
    pytest.param("c" * 64, True, id="c-64-characters"),
    pytest.param("d" * 65, False, id="d-65-characters"),
    pytest.param("ab cd", False, id="e-space"),
    pytest.param("ab@cd", False, id="f-at-sign"),
    pytest.param("", False, id="g-empty"),
    pytest.param("a.b_c-d", True, id="h-dot-underscore-hyphen"),
    pytest.param("AbC123", True, id="i-upper-case-and-digits"),
    pytest.param("-abc.", True, id="j-hyphen-first-dot-last"),
]


@pytest.mark.tc("TC-056")
@pytest.mark.parametrize(("name", "accepted"), LOGIN_NAME_CASES)
def test_login_name_boundaries(name: str, accepted: bool) -> None:
    client = admin_client(make_admin())
    before = User.objects.count()
    response = create(client, form_token(client), login_name=name, display_name="Valid Name")
    body = response.content.decode()
    assert response.status_code == 200
    if accepted:
        assert 'id="temp-password"' in body
        assert User.objects.count() == before + 1
        assert User.objects.get(login_name=name).login_name == name
    else:
        assert text("msg.loginname_invalid") in body and 'name="login_name"' in body
        assert 'id="temp-password"' not in body
        assert User.objects.count() == before


DISPLAY_NAME_CASES = [
    pytest.param("", False, id="a-empty"),
    pytest.param("x", True, id="b-1-character"),
    pytest.param("y" * 100, True, id="c-100-characters"),
    pytest.param("z" * 101, False, id="d-101-characters"),
    pytest.param("ab\x07cd", False, id="e-control-character-U+0007"),
]


@pytest.mark.tc("TC-228")
@pytest.mark.parametrize(("name", "accepted"), DISPLAY_NAME_CASES)
def test_display_name_boundaries(name: str, accepted: bool) -> None:
    client = admin_client(make_admin())
    before = User.objects.count()
    response = create(client, form_token(client), login_name="valid.name", display_name=name)
    body = response.content.decode()
    assert response.status_code == 200
    if accepted:
        assert 'id="temp-password"' in body
        assert User.objects.get(login_name="valid.name").display_name == name
        assert User.objects.count() == before + 1
    else:
        assert text("msg.displayname_invalid") in body and 'name="display_name"' in body
        assert 'id="temp-password"' not in body
        assert User.objects.count() == before


@pytest.mark.tc("TC-229")
def test_role_values_on_create_and_on_role_change() -> None:
    client = admin_client(make_admin())
    victim = make_user("Reporter", prefix="rep")
    before = User.objects.count()
    for bad in ("Owner", ""):  # (a), (b)
        response = create(client, form_token(client), login_name="role.case", role=bad)
        assert response.status_code == 200
        body = response.content.decode()
        assert text("msg.role_invalid") in body and 'name="role"' in body
        assert User.objects.count() == before
    response = create(client, form_token(client), login_name="role.case", role="Triager")  # (c)
    assert response.status_code == 200 and 'id="temp-password"' in response.content.decode()
    assert User.objects.get(login_name="role.case").role == "Triager"
    changed = client.post(f"/manage/users/{victim.pk}/role", {"role": "Owner"})  # (d)
    assert changed.status_code == 400
    assert text("msg.role_invalid") in changed.content.decode()
    victim.refresh_from_db()
    assert victim.role == "Reporter"
    assert audit_count("role_change") == 0


@pytest.mark.tc("TC-127")
def test_a_replayed_or_tokenless_create_post_is_a_409_without_a_password() -> None:
    """The API-023 half of TC-127; the API-027 half is the next test."""
    client = admin_client(make_admin())
    token = form_token(client)
    first = create(client, token, login_name="once.only")
    assert first.status_code == 200
    users, entries = User.objects.count(), audit_count()
    replay = create(client, token, login_name="twice.no")
    missing = client.post(NEW, {"login_name": "none.tok", "display_name": "D", "role": "Reporter"})
    for response in (replay, missing):
        assert response.status_code == 409
        body = response.content.decode()
        assert conflict_messages["already_submitted"] in body
        assert 'id="temp-password"' not in body and shown_password(first) not in body
    assert (User.objects.count(), audit_count()) == (users, entries)
    assert not User.objects.filter(login_name__in=["twice.no", "none.tok"]).exists()


@pytest.mark.tc("TC-127")
def test_a_replayed_or_tokenless_reset_post_is_a_409_without_a_password() -> None:
    """The API-027 half of TC-127: a replayed result page, a missing and a used confirm token."""
    admin = make_admin()
    client = admin_client(admin)
    target = make_user("Reporter", prefix="rep")
    token = confirm_token(client, target, "reset-password")
    first = act(client, target, "reset-password", token)
    assert first.status_code == 200
    password = shown_password(first)
    users, entries = User.objects.count(), audit_count()
    stored = User.objects.get(pk=target.pk).password
    replay = act(client, target, "reset-password", token)  # the POST of the result page again
    missing = act(client, target, "reset-password", None)
    consumed = act(client, target, "reset-password", token)  # a confirm token already consumed
    for response in (replay, missing, consumed):
        assert response.status_code == 409
        body = response.content.decode()
        assert conflict_messages["already_submitted"] in body
        assert 'id="temp-password"' not in body and password not in body
    assert (User.objects.count(), audit_count()) == (users, entries)
    assert User.objects.get(pk=target.pk).password == stored
    assert audit_count("password_reset") == 1


@pytest.mark.tc("TC-237")
def test_two_posts_with_one_token_create_exactly_one_account() -> None:
    admin = make_admin()
    token = form_token(admin_client(admin))
    clients = [admin_client(admin), admin_client(admin)]
    results = run_in_parallel(
        [functools.partial(create, c, token, login_name="race.one") for c in clients]
    )
    assert sorted(r.status_code for r in results) == [200, 409]
    refused = next(r for r in results if r.status_code == 409)
    assert conflict_messages["already_submitted"] in refused.content.decode()
    assert 'id="temp-password"' not in refused.content.decode()
    assert User.objects.filter(login_name="race.one").count() == 1
    assert audit_count("user_create") == 1
    assert token_rows(admin) == 0


@pytest.mark.tc("TC-260")
def test_the_301st_request_of_the_minute_on_the_role_endpoint_is_a_429_fragment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin = make_admin()
    target = make_user("Reporter", prefix="rep")
    key = session_for(admin)
    fixed = time.time()
    monkeypatch.setattr("sessions_app.middleware._now", lambda: fixed)
    Session.objects.filter(session_key=key).update(rate_minute=int(fixed // 60), rate_count=300)
    client = admin_client(admin, key=key)
    response = client.post(
        f"/manage/users/{target.pk}/role", {"role": "Triager"}, HTTP_HX_REQUEST="true"
    )
    assert response.status_code == 429
    assert response["Retry-After"] and response["X-Error-Fragment"] == "1"
    assert text("msg.too_many") in response.content.decode()
    target.refresh_from_db()
    assert target.role == "Reporter"


@pytest.mark.tc("TC-263")
def test_the_only_admin_demoting_themself_gets_a_400_fragment() -> None:
    admin = make_admin()
    response = admin_client(admin).post(
        f"/manage/users/{admin.pk}/role", {"role": "Triager"}, HTTP_HX_REQUEST="true"
    )
    assert response.status_code == 400
    assert response["X-Error-Fragment"] == "1"
    assert text("msg.last_admin") in response.content.decode()
    admin.refresh_from_db()
    assert admin.role == "Admin"


@pytest.mark.tc("TC-268")
def test_a_consumed_form_token_gets_a_409_fragment_under_htmx() -> None:
    client = admin_client(make_admin())
    token = form_token(client)
    assert create(client, token, login_name="used.once").status_code == 200
    users = User.objects.count()
    response = client.post(
        NEW,
        {"form_token": token, "login_name": "again", "display_name": "D", "role": "Reporter"},
        HTTP_HX_REQUEST="true",
    )
    assert response.status_code == 409
    assert response["X-Error-Fragment"] == "1"
    body = response.content.decode()
    assert conflict_messages["already_submitted"] in body
    assert 'id="temp-password"' not in body
    assert User.objects.count() == users


@pytest.mark.tc("TC-322")
def test_last_admin_refusal_is_a_400_and_a_second_admin_lets_the_change_through() -> None:
    admin = make_admin()
    make_user("Reporter", prefix="rep")
    second = make_admin("adm2", is_enabled=False)
    client = admin_client(admin)
    entries = audit_count()
    refused = client.post(f"/manage/users/{admin.pk}/role", {"role": "Reporter"})
    assert refused.status_code == 400
    assert text("msg.last_admin") in refused.content.decode()
    admin.refresh_from_db()
    assert admin.role == "Admin" and audit_count() == entries
    User.objects.filter(pk=second.pk).update(is_enabled=True)  # ADM2 is enabled as a second Admin
    allowed = client.post(f"/manage/users/{admin.pk}/role", {"role": "Reporter"})
    assert allowed.status_code == 302
    assert allowed["Location"] == "/manage/users/?notice=user_updated"
    admin.refresh_from_db()
    assert admin.role == "Reporter"
    assert audit_count() == entries + 1 and audit_count("role_change") == 1


@pytest.mark.tc("TC-334")
@pytest.mark.parametrize("case", ["a-invalid-name", "b-duplicate-pre-check", "c-duplicate-race"])
def test_a_refused_form_keeps_its_token_and_the_corrected_resubmit_works(
    case: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin = make_admin()
    alice = make_user("Reporter", prefix="alice")
    User.objects.filter(pk=alice.pk).update(login_name="alice")
    client = admin_client(admin)
    token = form_token(client)
    if case == "a-invalid-name":
        first = create(client, token, login_name="not valid")
        expected = text("msg.loginname_invalid")
    elif case == "b-duplicate-pre-check":
        first = create(client, token, login_name="ALICE")
        expected = "Login name already in use."
    else:
        monkeypatch.setattr("usermgmt.views.login_name_taken", lambda name: False)  # stubbed
        first = create(client, token, login_name="ALICE")  # the insert raises a duplicate key
        expected = "Login name already in use."
    assert first.status_code == 200
    body = first.content.decode()
    assert expected in body and 'id="temp-password"' not in body
    assert f'name="form_token" value="{token}"' in body  # the same hidden token
    assert token_rows(admin) == 1  # the row is still there
    users = User.objects.count()
    second = create(client, token, login_name="free.name")
    assert second.status_code == 200 and 'id="temp-password"' in second.content.decode()
    assert User.objects.count() == users + 1
    assert User.objects.filter(login_name="free.name").count() == 1
    assert token_rows(admin) == 0


# --- extra tests (no TC) --------------------------------------------------------------------


def test_the_list_shows_every_account_with_its_state_and_never_a_hash() -> None:
    admin = make_admin()
    locked = make_user("Reporter", prefix="lck", locked_until=timezone.now() + timedelta(minutes=5))
    disabled = make_user("Triager", prefix="dis", is_enabled=False)
    anonymised = User.objects.create(  # a placeholder row as ck_user_anonymised requires
        login_name="Anonymised user 7",
        display_name="Anonymised user 7",
        role="Reporter",
        is_enabled=False,
        anonymised=True,
        must_change_password=False,
    )
    page = admin_client(admin).get(LIST)
    body = page.content.decode()
    assert page.status_code == 200
    for account in (admin, locked, disabled, anonymised):
        assert account.login_name in body
    for state in ("Enabled", "Locked", "Disabled", "Disabled and anonymised"):
        assert f"<td>{state}</td>" in body
    assert "<td>Enrolled</td>" in body and "<td>Not enrolled</td>" in body
    assert "argon2" not in body and 'href="/manage/users/new"' in body
    assert f'action="/manage/users/{locked.pk}/role"' in body
    assert 'href="/manage/users/"' in body  # the Admin entry of the page shell


def test_the_notice_after_a_role_change_is_the_fixed_text() -> None:
    admin = make_admin()
    target = make_user("Reporter", prefix="rep")
    client = admin_client(admin)
    done = client.post(f"/manage/users/{target.pk}/role", {"role": "Triager"})
    assert done.status_code == 302
    page = client.get(done["Location"])
    assert text("msg.user_updated") in page.content.decode()
    target.refresh_from_db()
    assert target.role == "Triager"
    entry = AuditLog.objects.get(action="role_change")
    # CD-12: the entry carries the new role (this line asserted ``None`` before).
    assert (entry.actor_user_id, entry.target_id, entry.detail) == (
        admin.pk,
        target.pk,
        "role_triager",
    )


def test_the_same_role_changes_nothing_and_writes_no_entry() -> None:
    admin = make_admin()
    target = make_user("Triager", prefix="tri")
    done = admin_client(admin).post(f"/manage/users/{target.pk}/role", {"role": "Triager"})
    assert done.status_code == 302
    assert audit_count("role_change") == 0


def test_a_promoted_reporter_must_enrol_at_the_next_request() -> None:
    admin = make_admin()
    target = make_user("Reporter", prefix="rep")
    key = session_for(target)
    admin_client(admin).post(f"/manage/users/{target.pk}/role", {"role": "Admin"})
    page = signed_in_client(target, key=key).get("/")
    assert page.status_code == 302 and page["Location"] == "/account/mfa/enrol"


def test_other_roles_and_anonymous_visitors_are_refused_on_every_route() -> None:
    target = make_user("Reporter", prefix="rep")
    routes = [("get", LIST), ("get", NEW), ("post", f"/manage/users/{target.pk}/role")]
    for role in ("Reporter", "Triager"):
        user = make_user(role, prefix="other")
        client = signed_in_client(user, raise_request_exception=False)
        before = audit_count("access_denied")
        for method, path in routes:
            response = getattr(client, method)(path, {"role": "Admin"} if method == "post" else {})
            assert response.status_code == 403
        assert audit_count("access_denied") == before + len(routes)
        page = client.get("/")
        assert 'href="/manage/users/"' not in page.content.decode()
    target.refresh_from_db()
    assert target.role == "Reporter"
    for method, path in routes:
        stale = new_client()  # D-17 / VD-17: a session cookie whose row is gone (expired)
        stale.cookies["__Host-sessionid"] = "stale" * 8
        response = getattr(stale, method)(path)
        assert response.status_code == 302 and response["Location"].startswith("/login?")


def test_unknown_account_is_404_and_the_wrong_method_is_405() -> None:
    client = admin_client(make_admin())
    assert client.post("/manage/users/999999/role", {"role": "Reporter"}).status_code == 404
    assert client.get("/manage/users/999999/role").status_code == 405
    assert client.post(LIST).status_code == 405
    assert client.put(NEW).status_code == 405
    assert audit_count() == 0


def test_a_busy_hash_slot_is_a_429_and_the_token_stays(monkeypatch: pytest.MonkeyPatch) -> None:
    admin = make_admin()
    client = admin_client(admin)
    token = form_token(client)

    def busy(password: str) -> str:
        raise SlotsBusy

    monkeypatch.setattr("usermgmt.views.hash_password", busy)
    response = create(client, token, login_name="slot.busy")
    assert response.status_code == 429 and response["Retry-After"]
    assert text("msg.too_many") in response.content.decode()
    assert not User.objects.filter(login_name="slot.busy").exists()
    assert token_rows(admin) == 1


def test_a_form_token_of_another_admin_or_an_older_form_is_refused() -> None:
    first, second = make_admin("adm1"), make_admin("adm2")
    client_one, client_two = admin_client(first), admin_client(second)
    old = form_token(client_one)
    new = form_token(client_one)  # a new visit replaces the old token
    assert create(client_one, old, login_name="old.token").status_code == 409
    assert create(client_two, new, login_name="other.admin").status_code == 409
    assert create(client_one, new, login_name="right.token").status_code == 200
    assert User.objects.filter(login_name__in=["old.token", "other.admin"]).count() == 0


def test_a_post_without_a_csrf_token_is_refused_and_changes_nothing() -> None:
    """The control that the ``{% csrf_token %}`` markers of the two Admin forms stand for."""
    admin = make_admin()
    target = make_user("Reporter", prefix="rep")
    key = session_for(admin)
    client = signed_in_client(
        admin, key=key, enforce_csrf_checks=True, raise_request_exception=False
    )
    users = User.objects.count()
    refused_create = client.post(
        NEW, {"form_token": "x", "login_name": "csrf.no", "display_name": "D", "role": "Reporter"}
    )
    refused_role = client.post(f"/manage/users/{target.pk}/role", {"role": "Triager"})
    assert (refused_create.status_code, refused_role.status_code) == (403, 403)
    assert User.objects.count() == users
    target.refresh_from_db()
    assert target.role == "Reporter"
    # With the token of the page the same request goes through.
    token = csrf_token_of(client.get(LIST).content.decode())
    accepted = post_with_csrf(client, f"/manage/users/{target.pk}/role", token, {"role": "Triager"})
    assert accepted.status_code == 302


def test_the_new_account_can_sign_in_with_the_temporary_password_and_must_change_it() -> None:
    admin = make_admin()
    client = admin_client(admin)
    response = create(client, form_token(client), login_name="first.login")
    temporary = shown_password(response)
    fresh = new_client()
    signed = fresh.post("/login", {"login_name": "first.login", "password": temporary})
    assert signed.status_code == 302
    follow = fresh.get("/")
    assert follow.status_code == 302 and follow["Location"] == "/account/password"


def test_a_reloaded_temporary_password_page_shows_the_used_form_message_not_the_name_error() -> (
    None
):
    """D-14 (UAT step 12, TC-216, SCR-013, API-023): the resent POST meets a used token first.

    Before the fix the form checks ran first and the name that now exists answered "Login name
    already in use." The token check is read-only, so DC-016 holds (next test).
    """
    client = admin_client(make_admin())
    token = form_token(client)
    first = create(client, token, login_name="ada.sample", display_name="Ada Sample")
    assert first.status_code == 200
    password = shown_password(first)
    users, entries = User.objects.count(), audit_count()
    resend = create(client, token, login_name="ada.sample", display_name="Ada Sample")
    body = resend.content.decode()
    assert resend.status_code == 409
    assert conflict_messages["already_submitted"] in body
    assert "Login name already in use." not in body
    assert 'id="temp-password"' not in body and password not in body
    assert (User.objects.count(), audit_count()) == (users, entries)
    assert User.objects.filter(login_name="ada.sample").count() == 1


def test_a_validation_error_still_leaves_a_valid_form_token_unused() -> None:
    """D-14 and DC-016: the read-only token check must not use the token up."""
    admin = make_admin()
    client = admin_client(admin)
    token = form_token(client)
    refused = create(client, token, login_name="ab")  # too short: a 200 re-render
    assert refused.status_code == 200 and f'name="form_token" value="{token}"' in (
        refused.content.decode()
    )
    assert token_rows(admin) == 1
    assert create(client, token, login_name="ada.fixed").status_code == 200
