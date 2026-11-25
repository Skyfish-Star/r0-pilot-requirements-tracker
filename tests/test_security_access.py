"""Phase 5 security tests of the access controls (batch 2): routes, CSRF, headers, errors.

TC-021, TC-032, TC-068, TC-071, TC-073, TC-078, TC-085, TC-090, TC-091, TC-182, TC-282, TC-283,
TC-341 and TC-342. The URL enumeration comes from the active URL configuration (``route_support``),
so a route added later is covered without a change here. Each test sends what an attacker would:
the forged or stolen token, another user's object ID, the direct route that skips the form, the
replay, the value outside the allowlist. A refusal must leave the stored data as it was.

They need MariaDB, so they run in CI (CD-01) and are deselected locally with ``-m "not db"``;
the one test without the ``db`` marker (``check --deploy``) also runs locally. Every value is
generated. ``urls_security`` is the real URL configuration plus four test routes.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from django.test import Client
from django.urls import get_resolver
from django.utils.html import escape

from accounts import crypto, recovery, totp
from accounts.models import RecoveryCode, User
from accounts.slots import hash_slot
from accounts_support import (
    csrf_token_of,
    current_code,
    make_user,
    new_client,
    new_password,
    notice_area,
    session_for,
    shared_password,
    signed_in_client,
    text,
    without_csrf,
)
from admin_support import (
    LIST,
    UPDATED,
    act,
    confirm_token,
    confirm_url,
    make_admin,
    run_in_parallel,
    shown_password,
)
from attachments import quota
from attachments.models import Attachment
from attachments_support import stored
from audit.models import AuditLog
from items.models import Item
from items_support import capture, ensure_levels, make_item
from maintenance_support import run_command
from ops_support import set_rows
from policy.middleware import PUBLIC_VIEW_NAMES, is_declared, iter_views
from route_support import PUBLIC_NAMES, routed_urls
from sessions_app.models import ActionToken, Session
from tracker.errors import MESSAGES
from urls_security import GATE, POISON

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
    pytest.mark.urls("urls_security"),
]

ERR_403 = MESSAGES["msg.err_403"]
ERR_404 = MESSAGES["msg.err_404"]
ERR_500 = MESSAGES["msg.err_500"]
ERROR_ID = re.compile(r"Error ID: <code>[0-9a-f]{12}</code>")
TOKEN_FIELD = re.compile(r'name="form_token" value="([^"]*)"')
HX = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture(autouse=True)
def priority_levels(transactional_db: None) -> None:
    ensure_levels()


@pytest.fixture(autouse=True)
def volume(settings: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A temporary attachment root, as in the attachment tests."""
    root = tmp_path / "attachments"
    (root / "incoming").mkdir(parents=True)
    locks = tmp_path / "locks"
    locks.mkdir()
    settings.TRACKER_ATTACHMENT_ROOT = str(root)
    settings.TRACKER_UPLOAD_LOCK_DIR = str(locks)
    settings.TRACKER_SLOT_DIR = str(locks)
    settings.TRACKER_IMGWORKER_SOCKET = str(tmp_path / "absent.sock")
    monkeypatch.setattr(quota, "free_bytes", lambda: 50_000_000_000)
    yield root


def client_for(user: User, **kwargs: Any) -> Client:
    return signed_in_client(user, raise_request_exception=False, **kwargs)


def reporter(prefix: str = "rep") -> User:
    return make_user("Reporter", prefix=prefix)


def triager(prefix: str = "tri") -> User:
    return make_user("Triager", prefix=prefix)


def body_of(response: Any) -> str:
    return str(response.content.decode())


def state() -> tuple[Any, ...]:
    """Everything a refused request must leave as it was (the audit count is checked apart)."""
    return (
        list(User.objects.order_by("pk").values()),
        list(Item.objects.order_by("pk").values()),
        Attachment.objects.count(),
        ActionToken.objects.count(),
    )


def access_denied() -> int:
    return AuditLog.objects.filter(action="access_denied").count()


def ids_for(item: Item, attachment_id: int, user: User, action: str = "disable") -> dict[str, str]:
    return {
        "item_id": str(item.pk),
        "att_id": str(attachment_id),
        "user_id": str(user.pk),
        "action": action,
    }


# --- TC-021 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-021")
def test_every_url_is_refused_at_each_forced_stage(clock: Any, breach: Any) -> None:
    """Temporary password, then password changed but no TOTP, then enrolled (REQ-040, REQ-049)."""
    admin = make_user(
        "Admin",
        prefix="adm",
        must_change_password=True,
        temp_password_expires_at=clock.current + timedelta(hours=5),
    )
    other = reporter()
    item = make_item(other)
    urls = routed_urls(ids_for(item, 1, other))
    assert len(urls) >= 30, "the route enumeration found too few routes"
    client = new_client()
    signed_in = client.post(
        "/login", {"login_name": admin.login_name, "password": shared_password()}
    )
    assert (signed_in.status_code, signed_in["Location"]) == (302, "/")
    audit_before = AuditLog.objects.count()

    def sweep(allowed: set[str], target: str) -> None:
        before = state()
        for name, url in urls:
            if url in allowed:
                continue
            for method in ("get", "post"):
                response = getattr(client, method)(url)
                assert (response.status_code, response.get("Location")) == (302, target), (
                    method,
                    name,
                    url,
                )
        assert state() == before  # no refused request changed anything
        assert AuditLog.objects.count() == audit_before

    # Stage 1: the temporary password is still to be changed.
    sweep({"/account/password", "/logout"}, "/account/password")
    changed = client.post(
        "/account/password",
        {
            "current_password": shared_password(),
            "new_password": (fresh := new_password()),
            "new_password2": fresh,
        },
    )
    assert (changed.status_code, changed["Location"]) == (
        302,
        "/account/mfa/enrol?notice=pw_changed",
    )
    audit_before = AuditLog.objects.count()

    # Stage 2: the password is changed, an Admin must still enrol an authenticator app.
    sweep({"/account/mfa/enrol", "/logout"}, "/account/mfa/enrol")
    assert client.post("/account/mfa/enrol", {"step": "start"}).status_code == 302
    admin.refresh_from_db()
    assert admin.totp_pending_enc is not None
    secret = crypto.decrypt(admin.totp_pending_enc)
    code = current_code(secret, clock)
    enrolled = client.post("/account/mfa/enrol", {"step": "confirm", "code": code})
    assert enrolled.status_code == 200

    # Stage 3: enrolled, the item list opens.
    assert client.get("/").status_code == 200


# --- TC-032 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-032")
def test_no_http_route_performs_the_operator_mfa_reset() -> None:
    admin = make_admin()  # the only enabled Admin, who lost the device
    recovery.issue(admin)
    lost_session = session_for(admin)
    code, out, err = run_command("reset_mfa", admin.login_name, app="opsmgmt")
    assert code == 0 and err == ""
    entries = list(AuditLog.objects.filter(action="mfa_reset_operator"))
    assert len(entries) == 1 and entries[0].actor_type == "operator"
    admin.refresh_from_db()
    assert admin.totp_secret_enc is None
    assert RecoveryCode.objects.filter(user_id=admin.pk).count() == 0
    assert not Session.objects.filter(session_key=lost_session).exists()
    # At the next login the Admin must enrol before anything else.
    client = new_client()
    login = client.post("/login", {"login_name": admin.login_name, "password": shared_password()})
    assert (login.status_code, login["Location"]) == (302, "/")
    forced = client.get("/")
    assert (forced.status_code, forced["Location"]) == (302, "/account/mfa/enrol")

    # The Admin enrols again. Now every path with "reset" or "mfa" is tried by GET and POST: none
    # may remove the authenticator app or the recovery codes of the only Admin.
    User.objects.filter(pk=admin.pk).update(totp_secret_enc=crypto.encrypt(totp.new_secret()))
    recovery.issue(admin)
    other = reporter()
    item = make_item(other)
    paths: set[str] = set()
    for action in ("reset-mfa", "reset-password", "disable"):
        for _, url in routed_urls(ids_for(item, 1, admin, action)):
            if re.search(r"reset|mfa", url):
                paths.add(url)
    assert {"/account/mfa/enrol", f"/manage/users/{admin.pk}/reset-mfa"} <= paths
    adm_client = client_for(admin)
    secret_before = bytes(User.objects.get(pk=admin.pk).totp_secret_enc or b"")
    codes_before = RecoveryCode.objects.filter(user_id=admin.pk).count()
    for url in sorted(paths):
        for method in ("get", "post"):
            response = getattr(adm_client, method)(
                url, {"step": "start"} if method == "post" else {}
            )
            assert response.status_code in {400, 403, 404, 405, 409}, (method, url)
    admin.refresh_from_db()
    assert bytes(admin.totp_secret_enc or b"") == secret_before
    assert RecoveryCode.objects.filter(user_id=admin.pk).count() == codes_before == 10
    assert AuditLog.objects.filter(action__startswith="mfa_reset").count() == 1  # the operator's


# --- TC-068 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-068")
def test_every_post_route_refuses_a_missing_wrong_or_foreign_csrf_token() -> None:
    rep, tri, adm = reporter(), triager(), make_admin()
    item = make_item(rep)
    victim = reporter("victim")
    urls = routed_urls(ids_for(item, 1, victim))
    assert len(urls) >= 30
    for user in (rep, tri, adm):
        client = client_for(user, enforce_csrf_checks=True)
        token = csrf_token_of(body_of(client.get("/items/")))
        before = state()
        denied = access_denied()
        for name, url in urls:
            same_site = {"HTTP_ORIGIN": "https://testserver"}
            variants = {
                "no token": client.post(url, {}, **same_site),
                "wrong token": client.post(url, {"csrfmiddlewaretoken": "x" * 64}, **same_site),
                "foreign origin": client.post(
                    url, {"csrfmiddlewaretoken": token}, HTTP_ORIGIN="https://evil.example"
                ),
            }
            for label, response in variants.items():
                assert response.status_code == 403, (user.role, name, url, label)
        assert state() == before, user.role
        assert access_denied() == denied, user.role  # a CSRF failure is not a policy refusal
        # The control: the same client with the right token and origin is not refused at all.
        accepted = client.post(
            "/account/sessions/end-others",
            {"csrfmiddlewaretoken": token},
            HTTP_ORIGIN="https://testserver",
        )
        assert accepted.status_code == 302, user.role


# --- TC-071 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-071")
def test_the_301st_request_in_a_minute_is_429_with_retry_after(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rep = reporter()
    clock = [(int(time.time() // 60) + 2) * 60 + 1.0]  # the first second of a minute
    monkeypatch.setattr("sessions_app.middleware._now", lambda: clock[0])
    client = client_for(rep)
    statuses = [client.get("/items/").status_code for _ in range(300)]
    assert statuses == [200] * 300
    refused = client.get("/items/")
    assert refused.status_code == 429
    assert refused["Retry-After"] == "60"
    assert text("msg.too_many") in body_of(refused) or MESSAGES["msg.err_429"] in body_of(refused)
    # The count is per session: another session of the same account is not limited by it.
    assert client_for(rep).get("/items/").status_code == 200
    clock[0] += 60
    assert client.get("/items/").status_code == 200  # the next minute


# --- TC-073 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-073")
def test_every_route_redirects_or_401s_an_anonymous_request() -> None:
    other = reporter()
    item = make_item(other)
    urls = [
        (name, url)
        for name, url in routed_urls(ids_for(item, 1, other))
        if name not in PUBLIC_NAMES
    ]
    assert len(urls) >= 25
    before = state()
    anonymous = new_client(raise_request_exception=False)
    for name, url in urls:
        for method in ("get", "post"):
            plain = getattr(anonymous, method)(url)
            assert plain.status_code == 302, (method, name, url)
            assert plain["Location"].startswith("/login"), (method, name, url)
            htmx = getattr(anonymous, method)(url, **HX)
            assert htmx.status_code == 401, (method, name, url)
            assert htmx["HX-Redirect"].startswith("/login"), (method, name, url)
            assert item.title not in body_of(plain) + body_of(htmx)
    assert state() == before
    # The view without a policy declaration is refused for everyone, an Admin included, and the
    # enumeration test of the project finds it.
    undeclared = [
        name
        for name, view in iter_views(list(get_resolver().url_patterns))
        if not is_declared(view) and name not in PUBLIC_VIEW_NAMES
    ]
    assert undeclared == ["test_undeclared"]
    response = client_for(make_admin()).get("/test/undeclared")
    assert response.status_code == 403 and "secret" not in body_of(response)


# --- TC-078 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-078")
def test_reporter_and_triager_are_refused_on_every_admin_route() -> None:
    admin = make_admin()
    rep, tri = reporter(), triager()
    victim = make_user("Reporter", prefix="victim")
    adm_client = client_for(admin)
    stolen = confirm_token(adm_client, victim, "disable")  # an Admin's token, as a thief has it
    forms = adm_client.get("/manage/users/new")
    form_token = TOKEN_FIELD.search(body_of(forms)).group(1)  # type: ignore[union-attr]
    tokens_before = ActionToken.objects.count()
    before = state()
    denied = access_denied()
    other_audit = AuditLog.objects.exclude(action="access_denied").count()

    def requests(client: Client) -> list[Any]:
        base = f"/manage/users/{victim.pk}"
        junk = {"confirm_token": stolen}
        return [
            client.get(LIST),
            client.get("/manage/users/new"),
            client.get("/manage/audit"),
            client.get("/manage/status"),
            *(
                client.get(confirm_url(victim, a))
                for a in ("disable", "reset-password", "reset-mfa", "anonymise")
            ),
            client.post(
                "/manage/users/new",
                {
                    "form_token": form_token,
                    "login_name": "forged.admin",
                    "display_name": "F",
                    "role": "Admin",
                },
            ),
            client.post(f"{base}/role", {"role": "Admin"}),
            client.post(f"{base}/disable", junk),
            client.post(f"{base}/enable", {}),
            client.post(f"{base}/reset-password", junk),
            client.post(f"{base}/reset-mfa", junk),
            client.post(f"{base}/unlock", {}),
            client.post(f"{base}/anonymise", {**junk, "confirmation": "yes"}),
        ]

    for user in (rep, tri):
        responses = requests(client_for(user))
        assert [r.status_code for r in responses] == [403] * 16, user.role
        for response in responses:
            page = body_of(response)
            assert 'id="temp-password"' not in page
            assert victim.login_name not in page and victim.display_name not in page
    assert state() == before
    assert ActionToken.objects.count() == tokens_before
    assert not ActionToken.objects.filter(user_id__in=[rep.pk, tri.pk]).exists()
    assert access_denied() == denied + 32  # one entry per refused request
    assert AuditLog.objects.exclude(action="access_denied").count() == other_audit

    # The stolen token was not used up by the refusals: the Admin's own request still works.
    assert act(adm_client, victim, "disable", stolen).status_code == 302

    # The Admin gets every GET and every state-changing POST through.
    assert all(
        adm_client.get(url).status_code == 200
        for url in (LIST, "/manage/users/new", "/manage/audit", "/manage/status")
    )
    page_target = make_user("Triager", prefix="page", totp=True)
    off_target = make_user("Reporter", prefix="offpage", is_enabled=False)
    for action in ("disable", "reset-password", "reset-mfa"):
        assert adm_client.get(confirm_url(page_target, action)).status_code == 200
    assert adm_client.get(confirm_url(off_target, "anonymise")).status_code == 200
    created = adm_client.post(
        "/manage/users/new",
        {
            "form_token": TOKEN_FIELD.search(body_of(adm_client.get("/manage/users/new"))).group(1),  # type: ignore[union-attr]
            "login_name": "created.by.admin",
            "display_name": "Created",
            "role": "Triager",
        },
    )
    assert created.status_code == 200 and shown_password(created)
    target = make_user("Reporter", prefix="tgt")
    assert (
        adm_client.post(f"/manage/users/{target.pk}/role", {"role": "Triager"}).status_code == 302
    )
    disabled = make_user("Reporter", prefix="off", is_enabled=False)
    assert act(adm_client, disabled, "enable", None).status_code == 302
    reset = act(
        adm_client, target, "reset-password", confirm_token(adm_client, target, "reset-password")
    )
    assert reset.status_code == 200 and shown_password(reset)
    mfa_target = make_user("Triager", prefix="mfa", totp=True)
    assert (
        act(
            adm_client, mfa_target, "reset-mfa", confirm_token(adm_client, mfa_target, "reset-mfa")
        ).status_code
        == 302
    )
    locked = make_user("Reporter", prefix="lck", failed_login_count=5)
    assert act(adm_client, locked, "unlock", None).status_code == 302
    gone = make_user("Reporter", prefix="gone", is_enabled=False)
    anonymised = act(
        adm_client,
        gone,
        "anonymise",
        confirm_token(adm_client, gone, "anonymise"),
        confirmation="yes",
    )
    assert (anonymised.status_code, anonymised["Location"]) == (302, UPDATED)


# --- TC-085 ------------------------------------------------------------------------------------

INJECTION = "' OR '1'='1"


@pytest.mark.tc("TC-085")
def test_a_sql_injection_string_is_stored_as_text_and_changes_nothing() -> None:
    # (a) the login name of the login form
    anonymous = new_client()
    login = anonymous.post("/login", {"login_name": INJECTION, "password": shared_password()})
    assert login.status_code == 200 and text("msg.login_failed") in body_of(login)
    assert not Session.objects.filter(user_id__isnull=False).exists()

    # (b) the login name of the create-user form, as an Admin
    admin = make_admin()
    adm = client_for(admin)
    token = TOKEN_FIELD.search(body_of(adm.get("/manage/users/new"))).group(1)  # type: ignore[union-attr]
    users = User.objects.count()
    created = adm.post(
        "/manage/users/new",
        {
            "form_token": token,
            "login_name": INJECTION,
            "display_name": "Injected",
            "role": "Reporter",
        },
    )
    assert created.status_code == 200
    assert text("msg.loginname_invalid") in body_of(created) and 'name="login_name"' in body_of(
        created
    )
    assert 'id="temp-password"' not in body_of(created)
    assert User.objects.count() == users

    # (c) the title of the capture form, and two stacked-query and quote-breaking variants
    rep = reporter()
    client = client_for(rep)
    users = User.objects.count()  # taken after the account of this part exists
    for title in (INJECTION, "x'; DROP TABLE item; --", '" OR ""="'):
        count = Item.objects.count()
        response = capture(client, title=title)
        assert response.status_code == 302, title
        assert Item.objects.count() == count + 1
        assert Item.objects.get(title=title).title.encode() == title.encode()
        listing = body_of(client.get("/"))
        assert escape(title) in listing and listing.count(escape(title)) >= 1
    assert Item.objects.count() == 3

    # (d) the status filter of the list
    refused = client.get("/", {"status": INJECTION})
    assert refused.status_code == 400
    assert escape(INJECTION) not in body_of(refused) and "<table" not in body_of(refused)
    assert Item.objects.count() == 3 and User.objects.count() == users


# --- TC-090 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-090")
def test_a_500_a_404_and_a_403_show_only_the_generic_text(settings: Any) -> None:
    assert settings.DEBUG is False
    rep = reporter()
    client = client_for(rep)
    cases = [
        (client.get("/test/boom"), 500, ERR_500),
        (client.get("/items/999999/"), 404, ERR_404),
        (client.get("/no/such/route"), 404, ERR_404),
        (client.get("/manage/users/"), 403, ERR_403),
    ]
    forbidden = (
        "Traceback",
        "RuntimeError",
        'File "',
        "SECRET_KEY",
        "/srv/app",
        "settings.py",
        "SELECT",
        "user_account",
        str(settings.BASE_DIR),
        POISON,
    )
    for response, status, message in cases:
        page = body_of(response)
        assert response.status_code == status, page[:200]
        assert message in page
        assert ERROR_ID.search(page) is not None
        for word in forbidden:
            assert word not in page, (status, word)
        assert response["Cache-Control"] == "no-store"
    assert len({ERROR_ID.search(body_of(r)).group(0) for r, _, _ in cases}) == 4  # type: ignore[union-attr]


# --- TC-091 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-091")
def test_authenticated_responses_are_no_store_and_a_logged_out_cookie_shows_nothing() -> None:
    adm = make_admin()
    owner = reporter()
    other = reporter("other")
    item = make_item(owner, title="Private item title")
    attachment, _ = stored(item, adm)
    client = client_for(adm)
    key = client.cookies["__Host-sessionid"].value
    urls = routed_urls(ids_for(item, attachment.pk, other))

    def no_store(response: Any, label: str) -> None:
        assert "no-store" in response.get("Cache-Control", ""), (label, response.status_code)

    for name, url in urls:
        if name == "logout":
            continue
        no_store(client.get(url), f"GET {url}")
    for name, url in urls:
        if name == "logout":
            continue
        no_store(client.post(url, {}), f"POST {url}")
    page = client.get(f"/items/{item.pk}/")
    assert page.status_code == 200 and item.title in body_of(page)
    # The attachment again (a fresh one: the POST sweep removed the first) and the temporary
    # password page.
    again, _ = stored(item, adm)
    for kind in ("inline", "download"):
        file_response = client.get(f"/items/{item.pk}/attachments/{again.pk}/{kind}")
        assert file_response.status_code == 200
        no_store(file_response, kind)
    target = reporter("target")
    shown = act(client, target, "reset-password", confirm_token(client, target, "reset-password"))
    assert shown.status_code == 200 and shown_password(shown)
    no_store(shown, "temporary password page")

    # Log out, then press Back: the old cookie opens nothing and the page holds no item data.
    logout = client.post("/logout", {})
    assert logout.status_code == 302
    no_store(logout, "logout")
    assert not Session.objects.filter(session_key=key).exists()
    replay = new_client()
    replay.cookies["__Host-sessionid"] = key
    back = replay.get(f"/items/{item.pk}/")
    assert back.status_code == 302 and back["Location"].startswith("/login")
    assert item.title not in body_of(back)


# --- TC-182 ------------------------------------------------------------------------------------


def _max_age(response: Any) -> int:
    header = response["Strict-Transport-Security"]
    found = re.search(r"max-age=(\d+)", header)
    assert found is not None, header
    return int(found.group(1))


@pytest.mark.tc("TC-182")
def test_hsts_is_on_every_response() -> None:
    rep = reporter()
    item = make_item(rep)
    client = client_for(rep)
    responses = {
        "200 page": client.get("/items/"),
        "302 redirect": new_client().get("/items/"),
        "login page": new_client().get("/login"),
        "400": client.get("/", {"status": "Done"}),
        "403": client.get("/manage/users/"),
        "404": client.get("/items/999999/"),
        "405": client.post(f"/items/{item.pk}/"),
        "409": client.get("/test/conflict/stale"),
        "500": client.get("/test/boom"),
        "static file": new_client().get("/static/css/app.css"),
    }
    user = make_user("Reporter", prefix="busy")
    with hash_slot(), hash_slot():
        responses["429"] = new_client().post(
            "/login", {"login_name": user.login_name, "password": shared_password()}
        )
    set_rows(restore_state="pending", restore_reason="manual")
    responses["503"] = new_client().get("/login")
    expected = {
        "400": 400,
        "403": 403,
        "404": 404,
        "405": 405,
        "409": 409,
        "429": 429,
        "500": 500,
        "503": 503,
    }
    for label, status in expected.items():
        assert responses[label].status_code == status, label
    for label, response in responses.items():
        assert _max_age(response) >= 31_536_000, label


# --- TC-282 and TC-283 --------------------------------------------------------------------------

NOTICE_VALUES = [
    ("unknown", "unknown", None),
    ("script", "%3Cscript%3Ealert(1)%3C%2Fscript%3E", "<script>alert(1)</script>"),
    ("crlf", "item_saved%0d%0aSet-Cookie:x=1", "Set-Cookie:x=1"),
    ("upper", "ITEM_SAVED", "ITEM_SAVED"),
    ("long", "a" * 10_000, "a" * 10_000),
    ("empty", "", None),
]


def _check_value(client: Client, url: str, key: str) -> None:
    plain = client.get(url)
    assert plain.status_code == 200, url
    for label, quoted, raw in NOTICE_VALUES:
        response = client.get(f"{url}?{key}={quoted}")
        page = body_of(response)
        assert response.status_code == 200, (url, label)
        assert without_csrf(page) == without_csrf(body_of(plain)), (url, label)
        if raw is not None:
            assert raw not in page, (url, label)
            assert all(raw not in str(value) for value in response.headers.values()), (url, label)
        assert set(response.cookies) <= {"__Host-sessionid"}, (url, label)
        assert not any("x=1" in morsel.OutputString() for morsel in response.cookies.values())


@pytest.mark.tc("TC-282")
def test_unknown_notice_values_show_nothing() -> None:
    rep, adm = reporter(), make_admin()
    item = make_item(rep)
    rep_client, adm_client = client_for(rep), client_for(adm)
    for url in ("/", f"/items/{item.pk}/", "/account/mfa/enrol"):
        _check_value(rep_client, url, "notice")
        assert notice_area(body_of(rep_client.get(f"{url}?notice=nope"))).strip() == ""
    _check_value(adm_client, "/manage/users/", "notice")
    # The control: a code of the allowlist does show its text, so the checks above can fail.
    shown = rep_client.get("/?notice=item_saved")
    assert text("msg.item_saved") in notice_area(body_of(shown))


@pytest.mark.tc("TC-283")
def test_unknown_reason_and_notice_values_show_nothing_on_the_login_page() -> None:
    client = new_client()
    _check_value(client, "/login", "reason")
    plain = without_csrf(body_of(client.get("/login")))
    assert without_csrf(body_of(client.get("/login?notice=pw_changed"))) == plain
    assert text("msg.logged_out") in body_of(client.get("/login?reason=logged_out"))  # the control


# --- TC-341 and TC-342 --------------------------------------------------------------------------


def _rate_count(key: str) -> tuple[int, int]:
    row = Session.objects.values_list("rate_count", "rate_minute").get(session_key=key)
    return int(row[0]), int(row[1])


@pytest.mark.tc("TC-341")
def test_20_parallel_requests_count_exactly_20(monkeypatch: pytest.MonkeyPatch) -> None:
    rep = reporter()
    key = session_for(rep)
    fixed = time.time() // 60 * 60 + 1.0  # one minute bucket for the whole test
    monkeypatch.setattr("sessions_app.middleware._now", lambda: fixed)
    before, _ = _rate_count(key)

    def one() -> int:
        client = client_for(rep, key=key)
        return int(client.get("/items/").status_code)

    results = run_in_parallel([one] * 20)
    assert results == [200] * 20
    assert _rate_count(key)[0] == before + 20


@pytest.mark.tc("TC-342")
def test_a_slow_request_does_not_lower_the_rate_counter(monkeypatch: pytest.MonkeyPatch) -> None:
    rep = reporter()
    key = session_for(rep)
    fixed = time.time() // 60 * 60 + 1.0
    monkeypatch.setattr("sessions_app.middleware._now", lambda: fixed)
    GATE["entered"].clear()
    GATE["release"].clear()
    slow_result: list[int] = []

    def slow() -> None:
        try:
            slow_result.append(client_for(rep, key=key).get("/test/slow").status_code)
        finally:
            from django.db import connections

            connections.close_all()

    thread = threading.Thread(target=slow)
    thread.start()
    try:
        assert GATE["entered"].wait(timeout=20), "the slow request never started"
        counted_by_r1 = _rate_count(key)
        assert client_for(rep, key=key).get("/items/").status_code == 200  # R2
    finally:
        GATE["release"].set()
        thread.join(timeout=30)
    assert slow_result == [200]
    after, minute = _rate_count(key)
    assert after == counted_by_r1[0] + 1 == 2  # R1 and R2 both counted; the save did not lower it
    assert minute == counted_by_r1[1]
    assert Session.objects.get(session_key=key).session_data  # the payload was saved too
