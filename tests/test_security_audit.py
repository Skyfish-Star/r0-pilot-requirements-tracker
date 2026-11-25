"""Phase 5 security tests of the audit log (batch 3).

TC-051, TC-062, TC-152, TC-153, TC-160, TC-162, TC-163, TC-164, TC-230, TC-231 and TC-319. Each
event is triggered alone and the rows it adds are counted, so an event that writes too much, too
little or a name is found. A refusal, a stale request and a failed audit insert must leave exactly
what the TC says. They need MariaDB, so they run in CI (CD-01) and are deselected locally with
``-m "not db"``. Every value is generated.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from django.db import DatabaseError, connection
from django.test import Client
from django.utils import timezone

import audit
from accounts import crypto, recovery
from accounts.models import PendingLogin, RecoveryCode, User
from accounts_support import (
    current_code,
    make_user,
    new_client,
    new_password,
    session_for,
    shared_password,
    signed_in_client,
)
from admin_support import (
    UPDATED,
    act,
    admin_client,
    confirm_token,
    confirm_url,
    make_admin,
    shown_password,
    token_rows,
)
from attachments import imgclient, quota
from attachments.models import Attachment
from attachments_support import WorkerStub, png, upload
from audit.models import AuditLog
from items.models import Item
from items_support import ensure_levels, make_item, snapshot
from maintenance_support import run_command
from sessions_app.models import Session

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
    pytest.mark.urls("urls_accounts"),
]

TOKEN_FIELD = re.compile(r'name="form_token" value="([^"]*)"')
PASSWORD_LINE = re.compile(r"Temporary password \(shown once, valid 24 hours\): (\S+)")
ENROL = "/account/mfa/enrol"


@pytest.fixture(autouse=True)
def priority_levels(transactional_db: None) -> None:
    ensure_levels()


@pytest.fixture(autouse=True)
def volume(settings: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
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


@pytest.fixture
def worker(monkeypatch: pytest.MonkeyPatch) -> WorkerStub:
    stub = WorkerStub()
    monkeypatch.setattr(imgclient, "process", stub)
    return stub


def client_for(user: User, **kwargs: Any) -> Client:
    return signed_in_client(user, raise_request_exception=False, **kwargs)


def reporter(prefix: str = "rep") -> User:
    return make_user("Reporter", prefix=prefix)


def triager(prefix: str = "tri") -> User:
    return make_user("Triager", prefix=prefix)


def body_of(response: Any) -> str:
    return str(response.content.decode())


def added(event: Callable[[], Any]) -> list[str]:
    """The actions of the audit rows that ``event`` adds, sorted."""
    newest = AuditLog.objects.order_by("-id").values_list("id", flat=True).first() or 0
    event()
    return sorted(AuditLog.objects.filter(id__gt=newest).values_list("action", flat=True))


def table_dump() -> dict[str, str]:
    """Every row of every table of the three schemas as text, as a database dump holds it."""
    dump: dict[str, str] = {}
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT table_schema, table_name FROM information_schema.tables "
            "WHERE table_type = 'BASE TABLE' "
            "AND table_schema IN (DATABASE(), 'tracker_ops', 'tracker_audit')"
        )
        tables = list(cursor.fetchall())
        for schema, name in tables:
            cursor.execute(f"SELECT * FROM `{schema}`.`{name}`")  # noqa: S608 - names from the server
            parts = []
            for row in cursor.fetchall():
                for value in row:
                    if isinstance(value, bytes | memoryview):
                        parts.append(bytes(value).decode("latin-1"))
                    else:
                        parts.append(str(value))
            dump[f"{schema}.{name}"] = "\n".join(parts)
    return dump


def create_form_token(client: Client) -> str:
    page = client.get("/manage/users/new")
    assert page.status_code == 200
    match = TOKEN_FIELD.search(body_of(page))
    assert match is not None and match.group(1)
    return match.group(1)


# --- TC-051 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-051")
def test_enabling_an_account_writes_one_user_enable_entry() -> None:
    adm = make_admin()
    rep = reporter("off")
    User.objects.filter(pk=rep.pk).update(is_enabled=False)
    client = admin_client(adm)
    thief = client_for(reporter("thief"))
    assert thief.post(f"/manage/users/{rep.pk}/enable").status_code == 403  # no right, no entry
    assert AuditLog.objects.filter(action="user_enable").count() == 0

    response = client.post(f"/manage/users/{rep.pk}/enable")
    assert (response.status_code, response["Location"]) == (302, UPDATED)
    entries = list(AuditLog.objects.filter(action="user_enable"))
    assert len(entries) == 1
    entry = entries[0]
    assert (entry.actor_type, entry.actor_user_id) == ("user", adm.pk)
    assert (entry.target_type, entry.target_id, entry.outcome) == ("user", rep.pk, "success")
    # Enabling an enabled account again changes nothing and writes nothing.
    assert client.post(f"/manage/users/{rep.pk}/enable").status_code == 302
    assert AuditLog.objects.filter(action="user_enable").count() == 1


# --- TC-062 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-062")
def test_first_admin_create_logs_no_password(breach: Any, caplog: pytest.LogCaptureFixture) -> None:
    assert User.objects.count() == 0  # a fresh database
    with caplog.at_level(logging.DEBUG):
        code, out, err = run_command("create_first_admin", app="opsmgmt")
    assert code == 0 and err == ""
    found = PASSWORD_LINE.search(out)
    assert found is not None
    password = found.group(1)  # shown once, on the operator's terminal
    created = User.objects.get()
    entries = list(AuditLog.objects.all())
    assert [e.action for e in entries] == ["first_admin_create"]
    entry = entries[0]
    assert entry.actor_type == "operator" and entry.outcome == "success"
    assert (entry.target_type, entry.target_id) == ("user", created.pk)
    assert password not in "\n".join(table_dump().values())
    logged = caplog.text + "\n".join(
        f"{record.getMessage()} {record.args} {record.__dict__}" for record in caplog.records
    )
    assert password not in logged
    assert entry.detail is None


# --- TC-152 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-152")
def test_each_login_and_account_event_adds_exactly_its_entries(breach: Any, clock: Any) -> None:
    results: dict[str, list[str]] = {}
    results["E10"] = added(lambda: run_command("create_first_admin", app="opsmgmt"))
    adm = make_admin()
    adm_client = admin_client(adm)
    rep = reporter()
    wrong = "wrong-" + shared_password()

    def log_in(user: User, password: str) -> Any:
        return new_client().post("/login", {"login_name": user.login_name, "password": password})

    results["E1"] = added(lambda: log_in(rep, shared_password()))
    results["E2"] = added(lambda: log_in(rep, wrong))
    victim = reporter("lock")
    for _ in range(4):
        log_in(victim, wrong)
    results["E3"] = added(lambda: log_in(victim, wrong))
    results["E4"] = added(lambda: adm_client.post(f"/manage/users/{victim.pk}/unlock"))
    own = signed_in_client(rep)
    results["E5"] = added(
        lambda: own.post(
            "/account/password",
            {
                "current_password": shared_password(),
                "new_password": (fresh := new_password()),
                "new_password2": fresh,
            },
        )
    )
    results["E6"] = added(
        lambda: act(
            adm_client, rep, "reset-password", confirm_token(adm_client, rep, "reset-password")
        )
    )
    enrolling = reporter("enrol")
    enrol_client = signed_in_client(enrolling)

    def enrol() -> None:
        assert enrol_client.post(ENROL, {"step": "start"}).status_code == 302
        enrolling.refresh_from_db()
        secret = crypto.decrypt(enrolling.totp_pending_enc or b"")
        done = enrol_client.post(ENROL, {"step": "confirm", "code": current_code(secret, clock)})
        assert done.status_code == 200

    results["E7"] = added(enrol)
    results["E8"] = added(
        lambda: act(
            adm_client, enrolling, "reset-mfa", confirm_token(adm_client, enrolling, "reset-mfa")
        )
    )
    again = make_user("Reporter", prefix="op", totp=True)
    results["E9"] = added(lambda: run_command("reset_mfa", again.login_name, app="opsmgmt"))
    assert results == {
        "E1": ["login_success"],
        "E2": ["login_failure"],
        "E3": ["account_lock", "login_failure"],
        "E4": ["account_unlock"],
        "E5": ["password_change"],
        "E6": ["password_reset"],
        "E7": ["mfa_enrol"],
        "E8": ["mfa_reset"],
        "E9": ["mfa_reset_operator"],
        "E10": ["first_admin_create"],
    }


# --- TC-153 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-153")
def test_audit_entries_hold_ids_and_no_names(breach: Any, ledger_file: Path) -> None:
    adm = make_admin()
    adm_client = admin_client(adm)
    rep = reporter("known")
    wrong = "wrong-" + shared_password()
    # A failed login with a name that is nobody's, then events of many kinds.
    assert (
        new_client()
        .post("/login", {"login_name": "Jane Doe", "password": wrong}, REMOTE_ADDR="203.0.113.7")
        .status_code
        == 200
    )
    for _ in range(5):
        new_client().post("/login", {"login_name": rep.login_name, "password": wrong})
    created = adm_client.post(
        "/manage/users/new",
        {
            "form_token": create_form_token(adm_client),
            "login_name": "jane.doe.audit",
            "display_name": "Jane Doe",
            "role": "Reporter",
        },
    )
    assert created.status_code == 200
    person = User.objects.get(login_name="jane.doe.audit")
    item = make_item(rep, title="Jane Doe's item")
    assert (
        client_for(adm)
        .post(
            f"/items/{item.pk}/edit",
            {"title": "Jane Doe edited", "description": "d", "type": "requirement", "version": "1"},
        )
        .status_code
        == 302
    )
    assert (
        adm_client.post(f"/manage/users/{person.pk}/role", {"role": "Triager"}).status_code == 302
    )
    act(adm_client, person, "disable", confirm_token(adm_client, person, "disable"))
    act(
        adm_client,
        person,
        "anonymise",
        confirm_token(adm_client, person, "anonymise"),
        confirmation="yes",
    )

    rows = list(AuditLog.objects.order_by("id"))
    assert len(rows) >= 12
    kinds = {row.action for row in rows}
    assert {
        "login_failure",
        "account_lock",
        "user_create",
        "item_edit",
        "role_change",
        "anonymise",
    } <= kinds
    for row in rows:
        assert row.occurred_at is not None and row.action and row.outcome
        assert row.actor_type in {"user", "address", "system", "operator"}
        if row.actor_type == "user":
            assert row.actor_user_id is not None and row.actor_address is None
        elif row.actor_type == "address":
            assert row.actor_address is not None and len(bytes(row.actor_address)) in {4, 16}
            assert row.actor_user_id is None
    unknown = [r for r in rows if r.action == "login_failure" and r.target_id is None]
    known = [r for r in rows if r.action == "login_failure" and r.target_id == rep.pk]
    assert len(unknown) == 1 and unknown[0].target_type is None
    assert len(known) == 5 and {r.target_type for r in known} == {"user"}
    text = "\n".join(
        " ".join(
            str(v)
            for v in (
                r.actor_type,
                r.actor_user_id,
                r.actor_address,
                r.action,
                r.target_type,
                r.target_id,
                r.outcome,
                r.detail,
            )
        )
        for r in rows
    )
    for name in ("Jane Doe", "jane.doe", rep.login_name, rep.display_name, adm.login_name, "Jane"):
        assert name not in text, name


# --- TC-160 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-160")
def test_a_stale_request_a_refusal_and_a_failed_audit_insert_write_or_change_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, rep, tri = reporter("owner"), reporter(), triager()
    item = make_item(owner, status="New")
    client = client_for(tri)
    before = snapshot(item)
    entries = AuditLog.objects.count()

    # A stale version: 409, no change entry, no refusal entry (CD-07).
    stale = client.post(f"/items/{item.pk}/status", {"to": "In progress", "version": "9"})
    assert stale.status_code == 409
    assert snapshot(item) == before and AuditLog.objects.count() == entries

    # A policy refusal of REP: exactly one access_denied entry and nothing else.
    refused = client_for(rep).post(
        f"/items/{item.pk}/priority", {"priority": "High", "version": "1"}
    )
    assert refused.status_code == 403
    assert list(AuditLog.objects.order_by("id").values_list("action", flat=True)) == [
        "access_denied"
    ]
    assert snapshot(item) == before

    # The audit insert fails: every change is rolled back, the item is unchanged, no entry.
    entries = AuditLog.objects.count()
    other = make_item(owner, status="New", priority="Low")
    make_item(owner, status="New", priority="Low")  # a second item, so a move changes the rank
    other_before = snapshot(other)

    def forced(*args: Any, **kwargs: Any) -> None:
        raise DatabaseError("forced failure of the audit insert")

    version = {"version": "1"}
    requests = [
        ("status", {"to": "In progress", **version}),
        ("priority", {"priority": "High", **version}),
        ("assignee", {"assignee": str(rep.pk), **version}),
        ("rank", {"position": "2", **version}),
    ]
    for route, data in requests:
        with monkeypatch.context() as patched:
            patched.setattr(audit, "record", forced)
            failed = client.post(f"/items/{other.pk}/{route}", data)
        assert failed.status_code == 500, route
        assert snapshot(other) == other_before, route
        assert AuditLog.objects.count() == entries, route


# --- TC-162 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-162")
def test_own_account_requests_are_refused_and_other_admin_actions_work(breach: Any) -> None:
    adm, second = make_admin(), make_admin("adm2")
    rep = reporter()
    key = session_for(adm)
    client = admin_client(adm, key=key)
    stolen = confirm_token(client, rep, "reset-password")  # minted for REP, used on ADM below
    tokens = token_rows(adm)
    before = (adm.password, Session.objects.filter(user_id=adm.pk).count())
    denied = AuditLog.objects.filter(action="access_denied", target_id=adm.pk).count()
    refused = [
        client.get(confirm_url(adm, "reset-password")),  # API-047
        act(client, adm, "reset-password", stolen),  # API-027
        act(client, adm, "reset-password", None),
    ]
    assert [r.status_code for r in refused] == [403, 403, 403]
    assert all('id="temp-password"' not in body_of(r) for r in refused)
    adm.refresh_from_db()
    assert (adm.password, Session.objects.filter(user_id=adm.pk).count()) == before
    assert token_rows(adm) == tokens  # no confirm token was issued
    assert AuditLog.objects.filter(action="access_denied", target_id=adm.pk).count() == denied + 3

    reset = act(client, rep, "reset-password", stolen)  # the same token still works for REP
    assert reset.status_code == 200 and shown_password(reset)
    fresh = new_password()
    changed = client.post(
        "/account/password",
        {
            "current_password": shared_password(),
            "new_password": fresh,
            "new_password2": fresh,
        },
    )
    assert changed.status_code == 302
    assert second.pk != adm.pk


# --- TC-163 and TC-164 -------------------------------------------------------------------------


def _anonymise(adm_client: Client, person: User) -> None:
    act(adm_client, person, "disable", confirm_token(adm_client, person, "disable"))
    done = act(
        adm_client,
        person,
        "anonymise",
        confirm_token(adm_client, person, "anonymise"),
        confirmation="yes",
    )
    assert (done.status_code, done["Location"]) == (302, UPDATED)


@pytest.mark.tc("TC-163")
def test_anonymise_writes_one_entry_without_the_former_name(ledger_file: Path) -> None:
    adm = make_admin()
    person = make_user("Reporter", prefix="jane.doe.163")
    User.objects.filter(pk=person.pk).update(display_name="Jane Doe 163")
    _anonymise(admin_client(adm), person)
    entries = list(AuditLog.objects.filter(action="anonymise"))
    assert len(entries) == 1
    entry = entries[0]
    assert (entry.actor_type, entry.actor_user_id) == ("user", adm.pk)
    assert (entry.target_type, entry.target_id, entry.outcome) == ("user", person.pk, "success")
    assert entry.detail is None
    assert "jane.doe.163" not in table_dump()["tracker_audit.audit_log"]
    assert "Jane Doe 163" not in table_dump()["tracker_audit.audit_log"]


@pytest.mark.tc("TC-164")
def test_an_anonymised_account_keeps_no_name_or_credential(ledger_file: Path) -> None:
    adm = make_admin()
    person = make_user("Reporter", prefix="jane.doe.164", totp=True)
    User.objects.filter(pk=person.pk).update(display_name="Jane Doe 164")
    recovery.issue(person)
    PendingLogin.objects.create(
        token_hash=b"\x07" * 32, user_id=person.pk, expires_at=timezone.now() + timedelta(days=1)
    )
    session_for(person)
    item = make_item(person, description="Reported by Jane Doe 164 on the phone")
    names = ("jane.doe.164", "Jane Doe 164")
    assert any(name in text for text in table_dump().values() for name in names)
    _anonymise(admin_client(adm), person)

    person.refresh_from_db()
    assert person.login_name == f"Anonymised user {person.pk}"
    assert person.display_name == f"Anonymised user {person.pk}"
    assert person.password is None and person.totp_secret_enc is None
    assert person.totp_pending_enc is None
    assert person.role == "Reporter" and person.is_enabled is False and person.anonymised is True
    assert RecoveryCode.objects.filter(user_id=person.pk).count() == 0
    assert PendingLogin.objects.filter(user_id=person.pk).count() == 0
    assert Session.objects.filter(user_id=person.pk).count() == 0
    database = connection.settings_dict["NAME"]
    hits = {table for table, text in table_dump().items() if any(name in text for name in names)}
    assert hits == {f"{database}.item"}  # the former name survives only in free text of an item
    assert "Jane Doe 164" in Item.objects.get(pk=item.pk).description


# --- TC-230 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-230")
def test_each_user_event_adds_exactly_its_entry(ledger_file: Path) -> None:
    adm = make_admin()
    client = admin_client(adm)
    results: dict[str, list[str]] = {}

    def create() -> None:
        response = client.post(
            "/manage/users/new",
            {
                "form_token": create_form_token(client),
                "login_name": "created.event",
                "display_name": "Created",
                "role": "Reporter",
            },
        )
        assert response.status_code == 200

    results["A1"] = added(create)
    target = User.objects.get(login_name="created.event")
    results["A2"] = added(
        lambda: act(client, target, "disable", confirm_token(client, target, "disable"))
    )
    results["A3"] = added(lambda: act(client, target, "enable", None))
    results["A4"] = added(
        lambda: client.post(f"/manage/users/{target.pk}/role", {"role": "Triager"})
    )
    gone = make_user("Reporter", prefix="gone", is_enabled=False)

    def anonymise() -> None:
        token = confirm_token(client, gone, "anonymise")
        act(client, gone, "anonymise", token, confirmation="yes")

    results["A5"] = added(anonymise)
    assert results == {
        "A1": ["user_create"],
        "A2": ["user_disable"],
        "A3": ["user_enable"],
        "A4": ["role_change"],
        "A5": ["anonymise"],
    }


# --- TC-231 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-231")
def test_each_item_event_adds_exactly_its_entry(worker: WorkerStub) -> None:
    owner, rep, tri = reporter("owner"), reporter("rep"), triager()
    client = client_for(tri)
    item = make_item(owner, status="New", priority="Medium")
    ranked = [make_item(owner, priority="Low") for _ in range(3)]

    def version(i: Item) -> str:
        return str(Item.objects.get(pk=i.pk).version)

    results: dict[str, list[str]] = {}
    results["I1"] = added(
        lambda: client.post(
            f"/items/{item.pk}/status", {"to": "In progress", "version": version(item)}
        )
    )
    results["I2"] = added(
        lambda: client.post(
            f"/items/{item.pk}/priority", {"priority": "High", "version": version(item)}
        )
    )
    last = ranked[2]
    results["I3"] = added(
        lambda: client.post(f"/items/{last.pk}/rank", {"position": "1", "version": version(last)})
    )
    results["I4"] = added(
        lambda: client.post(
            f"/items/{item.pk}/assignee", {"assignee": str(rep.pk), "version": version(item)}
        )
    )
    results["I5"] = added(lambda: upload(client, item, png()))
    attachment = Attachment.objects.get(item_id=item.pk)
    results["I6"] = added(
        lambda: client.post(f"/items/{item.pk}/attachments/{attachment.pk}/remove")
    )
    results["I7"] = added(
        lambda: client_for(rep).post(
            f"/items/{ranked[0].pk}/priority", {"priority": "High", "version": version(ranked[0])}
        )
    )
    assert results == {
        "I1": ["status_change"],
        "I2": ["priority_change"],
        "I3": ["rank_change"],
        "I4": ["assignee_change"],
        "I5": ["attachment_upload"],
        "I6": ["attachment_remove"],
        "I7": ["access_denied"],
    }


# --- TC-319 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-319")
def test_requests_that_change_nothing_add_no_audit_row(monkeypatch: pytest.MonkeyPatch) -> None:
    owner, rep, tri, adm = reporter("owner"), reporter(), triager(), make_admin()
    item = make_item(owner, status="New")
    outcomes: dict[str, tuple[int, int]] = {}

    def step(label: str, call: Callable[[], Any]) -> Any:
        before = AuditLog.objects.count()
        response = call()
        outcomes[label] = (response.status_code, AuditLog.objects.count() - before)
        return response

    step("a", lambda: client_for(adm).get("/items/999999/"))
    tri_client = client_for(tri)
    step(
        "b",
        lambda: tri_client.post(
            f"/items/{item.pk}/priority", {"priority": "Urgent", "version": "1"}
        ),
    )
    step(
        "c",
        lambda: tri_client.post(f"/items/{item.pk}/status", {"to": "In progress", "version": "9"}),
    )

    fixed = time.time() // 60 * 60 + 1.0
    monkeypatch.setattr("sessions_app.middleware._now", lambda: fixed)
    busy = client_for(triager("busy"))
    for _ in range(300):
        assert busy.get("/items/").status_code == 200
    step("d", lambda: busy.get("/items/"))  # the 301st request of the minute
    step("e", lambda: new_client().get(f"/items/{item.pk}/"))
    refused = step(
        "f",
        lambda: client_for(rep).post(
            f"/items/{item.pk}/priority", {"priority": "High", "version": "1"}
        ),
    )
    assert refused.status_code == 403
    assert outcomes == {
        "a": (404, 0),
        "b": (400, 0),
        "c": (409, 0),
        "d": (429, 0),
        "e": (302, 0),
        "f": (403, 1),
    }
    newest = AuditLog.objects.order_by("-id").first()
    assert newest is not None and newest.action == "access_denied"
    assert (newest.actor_type, newest.actor_user_id) == ("user", rep.pk)
    assert AuditLog.objects.count() == 1
