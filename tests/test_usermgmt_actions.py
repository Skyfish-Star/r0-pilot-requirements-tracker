"""INC-06 tests: the confirmation page and the Admin row actions (API-025 to API-030, API-047).

TC-029, TC-035, TC-037, TC-043, TC-045, TC-048, TC-050, TC-128, TC-238 to TC-243, TC-270,
TC-281 and TC-335 to TC-338 are the planned cases (TC-127 is extended in ``test_usermgmt.py``);
the other tests have no TC. They need MariaDB, so they run in CI (CD-01) and are deselected
locally with ``-m "not db"``. The ledger tests without a database are in ``test_privacy_ledger.py``.
Every value is generated; the ledger file of each test is a temporary one.

TC-043, TC-048 and TC-050 name items of the accounts. Since INC-07 the item tables exist, so
each of the three also checks that the items of the account stay as they were (the account row is
changed, never deleted, and ``fk_item_reporter`` and ``fk_item_assignee`` are ``RESTRICT``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, timedelta
from pathlib import Path
from typing import Any

import pytest
from django.db import connection
from django.utils import timezone
from django.utils.html import escape

from accounts import recovery
from accounts.models import PendingLogin, RecoveryCode, User
from accounts.passwords import verify_password
from accounts.slots import SlotsBusy
from accounts_support import (
    csrf_token_of,
    make_user,
    new_client,
    notice_area,
    post_with_csrf,
    session_for,
    shared_hash,
    shared_password,
    signed_in_client,
    text,
)
from admin_support import (
    LIST,
    UPDATED,
    act,
    admin_client,
    audit_count,
    confirm_token,
    confirm_url,
    make_admin,
    rendezvous,
    run_in_parallel,
    shown_password,
    token_rows,
)
from audit.models import AuditLog
from items.models import Item
from items_support import make_item
from items_support import snapshot as item_snapshot
from privacy import ledger
from sessions_app import tokens
from sessions_app.models import ActionToken, Session
from tracker.errors import conflict_messages
from usermgmt import actions as usermgmt_actions
from usermgmt import views as usermgmt_views

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
    pytest.mark.urls("urls_accounts"),
]

REAL_CONSUME_SQL = tokens._CONSUME_SQL


@pytest.fixture(autouse=True)
def ledger_file(settings: Any, tmp_path: Path) -> Path:
    """No test writes to the real ledger path; each one gets an empty file of its own."""
    path = tmp_path / "anonymisations.jsonl"
    settings.TRACKER_LEDGER_PATH = str(path)
    return path


def login(user: User, password: str | None = None) -> Any:
    return new_client().post(
        "/login", {"login_name": user.login_name, "password": password or shared_password()}
    )


def row_of(body: str, login_name: str) -> str:
    """The table row of the account with this login name."""
    rows = [chunk for chunk in body.split("<tr>") if f"<td>{login_name}</td>" in chunk]
    assert len(rows) == 1, f"expected one row for {login_name}"
    return rows[0]


def freeze_database_time(monkeypatch: pytest.MonkeyPatch, clock: Any) -> None:
    """Make the consume statement compare with the frozen clock instead of the server clock."""
    moment = clock.current.astimezone(UTC).replace(tzinfo=None)
    literal = moment.isoformat(sep=" ", timespec="microseconds")
    sql = REAL_CONSUME_SQL.replace("CURRENT_TIMESTAMP(6)", f"'{literal}'")
    monkeypatch.setattr(tokens, "_CONSUME_SQL", sql)


def age_token(admin: User, purpose: str, seconds: int) -> None:
    """Make the live token of ``purpose`` ``seconds`` older, on the database clock."""
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE `tracker_ops`.`action_token` SET created_at = created_at - INTERVAL %s SECOND, "
            "expires_at = expires_at - INTERVAL %s SECOND WHERE user_id = %s AND purpose = %s",
            [seconds, seconds, admin.pk, purpose],
        )


def create_account(client: Any, login_name: str) -> str:
    """Create an account through API-023 and return its temporary password."""
    page = client.get("/manage/users/new")
    marker = 'name="form_token" value="'
    body = page.content.decode()
    token = body[body.index(marker) + len(marker) :].split('"', 1)[0]
    response = client.post(
        "/manage/users/new",
        {"form_token": token, "login_name": login_name, "display_name": "Temp", "role": "Reporter"},
    )
    assert response.status_code == 200
    return shown_password(response)


def reset_password(client: Any, target: User) -> str:
    """Reset a password through API-047 and API-027 and return the temporary password."""
    response = act(
        client, target, "reset-password", confirm_token(client, target, "reset-password")
    )
    assert response.status_code == 200
    return shown_password(response)


# --- the planned cases ----------------------------------------------------------------------


@pytest.mark.tc("TC-029")
def test_mfa_reset_removes_the_secret_and_the_codes_and_forces_enrolment_of_an_admin() -> None:
    admin, second = make_admin(), make_admin("adm2")
    rep = make_user("Reporter", prefix="rep", totp=True)
    for account in (rep, second):
        assert len(recovery.issue(account)) == 10
        session_for(account)
    client = admin_client(admin)
    for target in (rep, second):
        response = act(client, target, "reset-mfa", confirm_token(client, target, "reset-mfa"))
        assert (response.status_code, response["Location"]) == (302, UPDATED)
        target.refresh_from_db()
        assert target.totp_secret_enc is None and target.totp_pending_enc is None
        assert target.last_totp_step is None
        assert not RecoveryCode.objects.filter(user_id=target.pk).exists()
        assert not Session.objects.filter(user_id=target.pk).exists()  # SEC-080
    assert audit_count("mfa_reset") == 2

    # REP signs in with the password alone and is offered enrolment; ADM2 must enrol first.
    rep_client = new_client()
    signed = rep_client.post(
        "/login", {"login_name": rep.login_name, "password": shared_password()}
    )
    assert (signed.status_code, signed["Location"]) == (302, "/")
    assert rep_client.get("/").status_code == 200
    assert rep_client.get("/account/mfa/enrol").status_code == 200
    second_client = new_client()
    second_client.post("/login", {"login_name": second.login_name, "password": shared_password()})
    forced = second_client.get("/")
    assert (forced.status_code, forced["Location"]) == (302, "/account/mfa/enrol")

    # The Admin's own MFA cannot be reset from this screen (SEC-012).
    assert client.get(confirm_url(admin, "reset-mfa")).status_code == 403
    own = act(client, admin, "reset-mfa", "A" * 22)
    assert own.status_code == 403
    admin.refresh_from_db()
    assert admin.has_totp
    assert audit_count("mfa_reset") == 2
    assert AuditLog.objects.filter(action="access_denied", target_id=admin.pk).count() == 2


@pytest.mark.tc("TC-035")
def test_a_password_reset_shows_the_temporary_password_once_and_a_reload_is_a_409() -> None:
    admin = make_admin()
    rep = make_user("Reporter", prefix="rep")
    session_for(rep)
    client = admin_client(admin)
    before = rep.password
    token = confirm_token(client, rep, "reset-password")
    first = act(client, rep, "reset-password", token)
    assert first.status_code == 200 and first["Cache-Control"] == "no-store"
    password = shown_password(first)
    body = first.content.decode()
    assert len(password) == 16 and text("msg.temp_once") in body and "Valid for 24 hours." in body
    rep.refresh_from_db()
    assert rep.password != before and rep.password is not None
    assert verify_password(password, rep.password)[0] is True
    assert rep.must_change_password is True and rep.temp_password_expires_at is not None
    assert (
        timedelta(hours=23, minutes=59)
        < rep.temp_password_expires_at - timezone.now()
        < timedelta(hours=24, minutes=1)
    )
    assert not Session.objects.filter(user_id=rep.pk).exists()
    entries = AuditLog.objects.filter(action="password_reset")
    assert [(e.actor_user_id, e.target_id, e.detail) for e in entries] == [(admin.pk, rep.pk, None)]

    reload = act(client, rep, "reset-password", token)  # the same POST again
    assert reload.status_code == 409
    assert conflict_messages["already_submitted"] in reload.content.decode()
    assert (
        password not in reload.content.decode()
        and 'id="temp-password"' not in reload.content.decode()
    )
    assert password not in client.get(LIST).content.decode()
    rep.refresh_from_db()
    assert verify_password(password, rep.password or "")[0] is True  # not reset a second time
    assert audit_count("password_reset") == 1


@pytest.mark.tc("TC-037")
def test_temporary_passwords_expire_after_24_hours_for_creation_and_for_reset(clock: Any) -> None:
    admin = make_admin()
    client = admin_client(admin)
    created = {name: create_account(client, name) for name in ("made.early", "made.late")}
    reps = {name: make_user("Reporter", prefix=name) for name in ("early", "late")}
    reset = {name: reset_password(client, account) for name, account in reps.items()}

    clock.advance(hours=23, minutes=59)
    for name, password in (
        ("made.early", created["made.early"]),
        (reps["early"].login_name, reset["early"]),
    ):
        signed = new_client()
        response = signed.post("/login", {"login_name": name, "password": password})
        assert response.status_code == 302
        assert signed.get("/")["Location"] == "/account/password"  # a change is forced
    clock.advance(minutes=2)  # 24 h 01 min after issue
    for name, password in (
        ("made.late", created["made.late"]),
        (reps["late"].login_name, reset["late"]),
    ):
        response = new_client().post("/login", {"login_name": name, "password": password})
        assert response.status_code == 200
        assert text("msg.login_failed") in response.content.decode()


@pytest.mark.tc("TC-043", "TC-041")
def test_a_disabled_account_shows_as_disabled_and_its_sessions_end() -> None:
    """REP has 2 items; after the disable both are still there with REP as reporter."""
    admin = make_admin()
    rep = make_user("Reporter", prefix="rep")
    items = [make_item(rep, title=f"item of REP {n}") for n in (1, 2)]
    before = [item_snapshot(item) for item in items]
    key = session_for(rep)
    client = admin_client(admin)
    response = act(client, rep, "disable", confirm_token(client, rep, "disable"))
    assert (response.status_code, response["Location"]) == (302, UPDATED)
    rep.refresh_from_db()
    assert rep.is_enabled is False and rep.anonymised is False and rep.role == "Reporter"
    assert not Session.objects.filter(user_id=rep.pk).exists()  # SEC-021
    body = client.get(LIST).content.decode()
    assert "<td>Disabled</td>" in row_of(body, rep.login_name)
    assert [item_snapshot(item) for item in items] == before  # the 2 items are unchanged
    assert set(Item.objects.filter(reporter_id=rep.pk).values_list("pk", flat=True)) == {
        item.pk for item in items
    }
    listing = client.get("/").content.decode()
    assert all(item.title in listing for item in items)
    page = client.get(f"/items/{items[0].pk}/").content.decode()
    assert f'<dd class="col-sm-9">{rep.display_name}</dd>' in page  # still the reporter
    stale = signed_in_client(rep, key=key).get("/")
    assert stale.status_code == 302 and stale["Location"].startswith("/login")
    assert login(rep).status_code == 200  # the login is refused
    entry = AuditLog.objects.get(action="user_disable")
    assert (entry.actor_user_id, entry.target_id, entry.detail) == (admin.pk, rep.pk, None)


@pytest.mark.tc("TC-045")
def test_the_last_enabled_admin_cannot_be_demoted_or_disabled() -> None:
    admin = make_admin()
    client = admin_client(admin)
    entries = audit_count()
    demote = client.post(f"/manage/users/{admin.pk}/role", {"role": "Reporter"})
    page = client.get(confirm_url(admin, "disable"))  # no token is issued
    posted = act(client, admin, "disable", "A" * 22)
    for response in (demote, page, posted):
        assert response.status_code == 400
        assert text("msg.last_admin") in response.content.decode()
    assert token_rows(admin) == 0
    admin.refresh_from_db()
    assert admin.role == "Admin" and admin.is_enabled and audit_count() == entries

    make_admin("adm2")  # a second enabled Admin
    allowed = client.post(f"/manage/users/{admin.pk}/role", {"role": "Reporter"})
    assert (allowed.status_code, allowed["Location"]) == (302, UPDATED)
    admin.refresh_from_db()
    assert admin.role == "Reporter"


@pytest.mark.tc("TC-048")
def test_anonymise_replaces_the_names_deletes_the_credentials_and_refuses_the_rest(
    ledger_file: Path,
) -> None:
    admin = make_admin()
    rep = make_user("Reporter", prefix="rep", is_enabled=False, totp=True)
    enabled = make_user("Reporter", prefix="rep2")
    untouched = make_user("Triager", prefix="tri", is_enabled=False)
    recovery.issue(rep)
    session_for(rep)
    reported = make_item(rep, title="reported by REP")
    assigned = make_item(enabled, title="assigned to REP", assignee=rep)
    items_before = [item_snapshot(reported), item_snapshot(assigned)]
    client = admin_client(admin)

    token = confirm_token(client, rep, "anonymise")
    done = act(client, rep, "anonymise", token, confirmation="yes")
    assert (done.status_code, done["Location"]) == (302, UPDATED)
    rep.refresh_from_db()
    placeholder = f"Anonymised user {rep.pk}"
    assert (rep.login_name, rep.display_name) == (placeholder, placeholder)
    assert rep.anonymised is True and rep.is_enabled is False and rep.role == "Reporter"
    assert rep.password is None and rep.totp_secret_enc is None and rep.totp_pending_enc is None
    assert rep.last_totp_step is None and rep.must_change_password is False
    assert rep.temp_password_expires_at is None
    assert not RecoveryCode.objects.filter(user_id=rep.pk).exists()
    assert not Session.objects.filter(user_id=rep.pk).exists()
    assert placeholder in row_of(client.get(LIST).content.decode(), placeholder)
    entry = AuditLog.objects.get(action="anonymise")
    assert (entry.actor_user_id, entry.target_type, entry.target_id) == (admin.pk, "user", rep.pk)
    assert [uid for uid, _ in ledger.read_all()] == [rep.pk]
    assert ledger_file.read_text(encoding="utf-8").count("\n") == 1
    # The items stay with the account row as reporter and assignee, unchanged, and now show the
    # placeholder (REQ-044).
    assert [item_snapshot(reported), item_snapshot(assigned)] == items_before
    assert (reported.reporter_id, assigned.assignee_id) == (rep.pk, rep.pk)
    reporter_page = client.get(f"/items/{reported.pk}/").content.decode()
    assert f'<dd class="col-sm-9">{placeholder}</dd>' in reporter_page
    assignee_page = client.get(f"/items/{assigned.pk}/").content.decode()
    assert f'<dd class="col-sm-9">{placeholder} (disabled)</dd>' in assignee_page

    entries = audit_count()
    for account in (enabled, rep):  # an enabled account, then the same one again
        refused = act(client, account, "anonymise", "A" * 22, confirmation="yes")
        assert refused.status_code == 400
        assert text("msg.anon_refused") in refused.content.decode()
        assert client.get(confirm_url(account, "anonymise")).status_code == 400
    enabled.refresh_from_db()
    assert enabled.anonymised is False and enabled.login_name != f"Anonymised user {enabled.pk}"

    token = confirm_token(client, untouched, "anonymise")  # the box is not ticked
    refused = act(client, untouched, "anonymise", token)
    assert refused.status_code == 400
    assert escape(text("msg.confirm_tick")) in refused.content.decode()
    untouched.refresh_from_db()
    assert untouched.anonymised is False and untouched.password is not None
    assert audit_count() == entries and len(ledger.read_all()) == 1


@pytest.mark.tc("TC-050")
def test_a_disabled_account_can_be_enabled_again_and_an_anonymised_one_cannot() -> None:
    """The items of REP are unchanged by the disable state, the enable and the login."""
    admin = make_admin()
    rep = make_user("Reporter", prefix="rep", is_enabled=False)
    items = [make_item(rep, title="REP item"), make_item(admin, title="assigned", assignee=rep)]
    before = [item_snapshot(item) for item in items]
    placeholder = User.objects.create(
        login_name="Anonymised user 9",
        display_name="Anonymised user 9",
        role="Reporter",
        is_enabled=False,
        anonymised=True,
        must_change_password=False,
    )
    assert login(rep).status_code == 200  # refused while disabled
    client = admin_client(admin)
    enabled = client.post(f"/manage/users/{rep.pk}/enable")
    assert (enabled.status_code, enabled["Location"]) == (302, UPDATED)
    signed = login(rep)  # the old password
    assert (signed.status_code, signed["Location"]) == (302, "/")
    assert [item_snapshot(item) for item in items] == before  # the items are unchanged
    assert (items[0].reporter_id, items[1].assignee_id) == (rep.pk, rep.pk)
    entry = AuditLog.objects.get(action="user_enable")
    assert (entry.actor_user_id, entry.target_id) == (admin.pk, rep.pk)

    refused = client.post(f"/manage/users/{placeholder.pk}/enable")
    assert refused.status_code == 400
    assert text("msg.enable_anonymised") in refused.content.decode()
    placeholder.refresh_from_db()
    assert placeholder.is_enabled is False and audit_count("user_enable") == 1


@dataclass(frozen=True)
class Flow:
    """One of the four confirmed actions, with what its success and its refusals look like."""

    action: str
    conflict: str  # the ConflictError code of its endpoint (conflict_messages)
    success: int
    extra: dict[str, str]
    make: Callable[[], User]

    def new_target(self) -> User:
        return self.make()


FLOWS = [
    Flow("disable", "confirm_expired", 302, {}, lambda: make_user("Reporter", prefix="t")),
    Flow("reset-password", "already_submitted", 200, {}, lambda: make_user("Reporter", prefix="t")),
    Flow(
        "reset-mfa",
        "confirm_expired",
        302,
        {},
        lambda: make_user("Reporter", prefix="t", totp=True),
    ),
    Flow(
        "anonymise",
        "confirm_expired",
        302,
        {"confirmation": "yes"},
        lambda: make_user("Reporter", prefix="t", is_enabled=False),
    ),
]


def snapshot(account: User) -> tuple[Any, ...]:
    account.refresh_from_db()
    return (
        account.is_enabled,
        account.anonymised,
        account.password,
        account.totp_secret_enc,
        account.login_name,
        account.must_change_password,
    )


@pytest.mark.tc("TC-128")
@pytest.mark.parametrize("flow", FLOWS, ids=[flow.action for flow in FLOWS])
def test_every_token_failure_of_the_four_actions_is_a_409_and_changes_nothing(
    flow: Flow, clock: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin = make_admin()
    client = admin_client(admin)
    expected = conflict_messages[flow.conflict]
    target, holder, winner = flow.new_target(), flow.new_target(), flow.new_target()
    other_action = "reset-mfa" if flow.action != "reset-mfa" else "reset-password"
    before = snapshot(target)
    entries = audit_count()

    def refused(response: Any) -> None:
        assert response.status_code == 409
        assert expected in response.content.decode()
        assert snapshot(target) == before and audit_count() == entries

    refused(act(client, target, flow.action, None, **flow.extra))  # no token
    other = confirm_token(client, target, other_action)  # a token of another action
    refused(act(client, target, flow.action, other, **flow.extra))
    for_other_user = confirm_token(client, holder, flow.action)  # a token of another account
    refused(act(client, target, flow.action, for_other_user, **flow.extra))

    stale = confirm_token(client, target, flow.action)  # 5 min 01 s old
    clock.advance(minutes=5, seconds=1)
    freeze_database_time(monkeypatch, clock)
    refused(act(client, target, flow.action, stale, **flow.extra))
    clock.advance(minutes=-5, seconds=-1)

    # A token that is 4 min 59 s old still works; the same token again is a used one.
    fresh = confirm_token(client, winner, flow.action)
    clock.advance(minutes=4, seconds=59)
    freeze_database_time(monkeypatch, clock)
    done = act(client, winner, flow.action, fresh, **flow.extra)
    assert done.status_code == flow.success
    replay = act(client, winner, flow.action, fresh, **flow.extra)
    if flow.action == "anonymise":
        # The account is anonymised now, so the state refusal (400, DC-016: before the consume)
        # answers first. The consumed token itself is shown through a token row that is gone.
        assert replay.status_code == 400
        assert text("msg.anon_refused") in replay.content.decode()
        spare = flow.new_target()
        gone = confirm_token(client, spare, "anonymise")
        ActionToken.objects.filter(user_id=admin.pk, purpose="anonymise").delete()
        used = act(client, spare, "anonymise", gone, **flow.extra)
        assert used.status_code == 409 and expected in used.content.decode()
        assert snapshot(spare)[1] is False
    else:
        assert replay.status_code == 409 and expected in replay.content.decode()
    assert audit_count() == entries + 1  # only the one success wrote an entry


@pytest.mark.tc("TC-238")
def test_two_posts_of_one_disable_token_disable_once() -> None:
    admin = make_admin()
    rep = make_user("Reporter", prefix="rep")
    token = confirm_token(admin_client(admin), rep, "disable")
    clients = [admin_client(admin), admin_client(admin)]
    results = run_in_parallel([lambda c=c: act(c, rep, "disable", token) for c in clients])
    assert sorted(r.status_code for r in results) == [302, 409]
    refused = next(r for r in results if r.status_code == 409)
    assert conflict_messages["confirm_expired"] in refused.content.decode()
    rep.refresh_from_db()
    assert rep.is_enabled is False and audit_count("user_disable") == 1


@pytest.mark.tc("TC-239")
def test_two_posts_of_one_reset_token_give_one_password() -> None:
    admin = make_admin()
    rep = make_user("Reporter", prefix="rep")
    before = rep.password
    token = confirm_token(admin_client(admin), rep, "reset-password")
    clients = [admin_client(admin), admin_client(admin)]
    results = run_in_parallel([lambda c=c: act(c, rep, "reset-password", token) for c in clients])
    assert sorted(r.status_code for r in results) == [200, 409]
    shown = next(r for r in results if r.status_code == 200)
    refused = next(r for r in results if r.status_code == 409)
    password = shown_password(shown)
    assert conflict_messages["already_submitted"] in refused.content.decode()
    assert (
        password not in refused.content.decode()
        and 'id="temp-password"' not in refused.content.decode()
    )
    rep.refresh_from_db()
    assert rep.password != before and verify_password(password, rep.password or "")[0] is True
    assert audit_count("password_reset") == 1


@pytest.mark.tc("TC-240")
def test_two_posts_of_one_mfa_reset_token_reset_once() -> None:
    admin = make_admin()
    rep = make_user("Reporter", prefix="rep", totp=True)
    token = confirm_token(admin_client(admin), rep, "reset-mfa")
    clients = [admin_client(admin), admin_client(admin)]
    results = run_in_parallel([lambda c=c: act(c, rep, "reset-mfa", token) for c in clients])
    assert sorted(r.status_code for r in results) == [302, 409]
    refused = next(r for r in results if r.status_code == 409)
    assert conflict_messages["confirm_expired"] in refused.content.decode()
    rep.refresh_from_db()
    assert rep.has_totp is False and audit_count("mfa_reset") == 1


@pytest.mark.tc("TC-241")
def test_two_posts_of_one_anonymise_token_anonymise_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin = make_admin()
    rep = make_user("Reporter", prefix="rep", is_enabled=False)
    token = confirm_token(admin_client(admin), rep, "anonymise")
    # Both requests pass their state checks before either consumes, so the race is the one tested.
    monkeypatch.setattr(
        usermgmt_actions, "consume_token", rendezvous(usermgmt_actions.consume_token)
    )
    clients = [admin_client(admin), admin_client(admin)]
    results = run_in_parallel(
        [lambda c=c: act(c, rep, "anonymise", token, confirmation="yes") for c in clients]
    )
    assert sorted(r.status_code for r in results) == [302, 409]
    refused = next(r for r in results if r.status_code == 409)
    assert conflict_messages["confirm_expired"] in refused.content.decode()
    rep.refresh_from_db()
    assert rep.anonymised is True
    assert audit_count("anonymise") == 1 and [uid for uid, _ in ledger.read_all()] == [rep.pk]


@pytest.mark.tc("TC-242")
def test_a_failure_after_the_consume_rolls_back_and_the_token_works_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin = make_admin()
    rep = make_user("Reporter", prefix="rep")
    client = admin_client(admin)
    token = confirm_token(client, rep, "disable")

    def forced_failure(user: Any) -> int:
        raise RuntimeError("forced failure after the consume")

    original = usermgmt_actions.revoke_all
    monkeypatch.setattr(usermgmt_actions, "revoke_all", forced_failure)
    failed = act(client, rep, "disable", token)
    assert failed.status_code == 500
    rep.refresh_from_db()
    assert rep.is_enabled is True
    assert token_rows(admin, "disable") == 1  # the consume was rolled back with the action
    assert audit_count("user_disable") == 0

    monkeypatch.setattr(usermgmt_actions, "revoke_all", original)
    again = act(client, rep, "disable", token)
    assert (again.status_code, again["Location"]) == (302, UPDATED)
    rep.refresh_from_db()
    assert rep.is_enabled is False and token_rows(admin, "disable") == 0


@pytest.mark.tc("TC-243")
def test_a_new_visit_replaces_the_confirm_token_and_two_visits_at_once_leave_one_row() -> None:
    admin = make_admin()
    rep = make_user("Reporter", prefix="rep")
    client = admin_client(admin)
    first = confirm_token(client, rep, "reset-password")
    second = confirm_token(client, rep, "reset-password")
    assert first != second and token_rows(admin) == 1
    replaced = act(client, rep, "reset-password", first)
    assert replaced.status_code == 409
    assert conflict_messages["already_submitted"] in replaced.content.decode()
    assert token_rows(admin, "reset-password") == 1  # the second token is still the live one

    clients = [admin_client(admin), admin_client(admin)]
    results = run_in_parallel(
        [lambda c=c: c.get(confirm_url(rep, "reset-password")) for c in clients]
    )
    assert [r.status_code for r in results] == [200, 200]
    assert token_rows(admin) == 1 and token_rows(admin, "reset-password") == 1


@pytest.mark.tc("TC-270")
def test_an_expired_confirm_token_under_htmx_is_a_409_fragment() -> None:
    admin = make_admin()
    rep = make_user("Reporter", prefix="rep")
    client = admin_client(admin)
    token = confirm_token(client, rep, "disable")
    age_token(admin, "disable", 301)  # 5 min 01 s old
    response = client.post(
        f"/manage/users/{rep.pk}/disable", {"confirm_token": token}, HTTP_HX_REQUEST="true"
    )
    assert response.status_code == 409 and response["X-Error-Fragment"] == "1"
    assert conflict_messages["confirm_expired"] in response.content.decode()
    rep.refresh_from_db()
    assert rep.is_enabled is True


@pytest.mark.tc("TC-281")
def test_every_row_action_redirects_to_the_list_and_shows_the_notice_once() -> None:
    admin = make_admin()
    client = admin_client(admin)
    role_target = make_user("Reporter", prefix="role")
    disable_target = make_user("Reporter", prefix="dis")
    enable_target = make_user("Reporter", prefix="ena", is_enabled=False)
    mfa_target = make_user("Reporter", prefix="mfa", totp=True)
    locked_target = make_user(
        "Reporter",
        prefix="lck",
        failed_login_count=5,
        locked_until=timezone.now() + timedelta(minutes=9),
    )
    anon_target = make_user("Reporter", prefix="anon", is_enabled=False)
    calls = {
        "API-024": lambda: client.post(f"/manage/users/{role_target.pk}/role", {"role": "Triager"}),
        "API-025": lambda: act(
            client, disable_target, "disable", confirm_token(client, disable_target, "disable")
        ),
        "API-026": lambda: act(client, enable_target, "enable", None),
        "API-028": lambda: act(
            client, mfa_target, "reset-mfa", confirm_token(client, mfa_target, "reset-mfa")
        ),
        "API-029": lambda: act(client, locked_target, "unlock", None),
        "API-030": lambda: act(
            client,
            anon_target,
            "anonymise",
            confirm_token(client, anon_target, "anonymise"),
            confirmation="yes",
        ),
    }
    for api, call in calls.items():
        response = call()
        assert response.status_code == 302, api
        assert response["Location"] == UPDATED, api
        page = client.get(response["Location"])
        assert notice_area(page.content.decode()).count(text("msg.user_updated")) == 1, api
    locked_target.refresh_from_db()
    assert (locked_target.failed_login_count, locked_target.locked_until) == (0, None)


@pytest.mark.tc("TC-335")
def test_an_unticked_anonymise_box_keeps_the_token_and_the_page_comes_back() -> None:
    admin = make_admin()
    rep = make_user("Reporter", prefix="rep", is_enabled=False)
    client = admin_client(admin)
    token = confirm_token(client, rep, "anonymise")
    refused = act(client, rep, "anonymise", token)
    assert refused.status_code == 400
    body = refused.content.decode()
    assert escape(text("msg.confirm_tick")) in body
    assert f'name="confirm_token" value="{token}"' in body  # the same token, still valid
    assert 'name="confirmation"' in body and refused["Cache-Control"] == "no-store"
    rep.refresh_from_db()
    assert rep.anonymised is False and token_rows(admin, "anonymise") == 1
    ticked = act(client, rep, "anonymise", token, confirmation="yes")
    assert ticked.status_code == 302
    rep.refresh_from_db()
    assert rep.login_name == f"Anonymised user {rep.pk}" and rep.anonymised is True


@pytest.mark.tc("TC-336")
def test_the_last_admin_refusal_leaves_the_confirm_token_for_a_later_try() -> None:
    admin, second = make_admin(), make_admin("adm2")
    client = admin_client(admin)
    token = confirm_token(client, admin, "disable")  # two enabled Admins: allowed
    User.objects.filter(pk=second.pk).update(is_enabled=False)  # ADM is now the only enabled Admin

    refused = act(client, admin, "disable", token)
    assert refused.status_code == 400 and text("msg.last_admin") in refused.content.decode()
    assert token_rows(admin, "disable") == 1
    rows = token_rows(admin)
    demote = client.post(f"/manage/users/{admin.pk}/role", {"role": "Reporter"})
    assert demote.status_code == 400 and text("msg.last_admin") in demote.content.decode()
    assert token_rows(admin) == rows
    admin.refresh_from_db()
    assert admin.is_enabled and admin.role == "Admin"

    assert client.post(f"/manage/users/{second.pk}/enable").status_code == 302
    done = act(client, admin, "disable", token)  # the same token
    assert (done.status_code, done["Location"]) == (302, UPDATED)
    admin.refresh_from_db()
    assert admin.is_enabled is False
    assert not Session.objects.filter(user_id=admin.pk).exists()  # the caller's own sessions too


@pytest.mark.tc("TC-337")
def test_an_anonymise_refusal_leaves_the_token_and_it_works_once_the_state_is_right() -> None:
    admin, second = make_admin(), make_admin("adm2")
    rep = make_user("Reporter", prefix="rep", is_enabled=False)
    client, second_client = admin_client(admin), admin_client(second)
    token = confirm_token(client, rep, "anonymise")
    assert second_client.post(f"/manage/users/{rep.pk}/enable").status_code == 302

    refused = act(client, rep, "anonymise", token, confirmation="yes")
    assert refused.status_code == 400 and text("msg.anon_refused") in refused.content.decode()
    rep.refresh_from_db()
    assert rep.is_enabled is True and rep.anonymised is False
    assert token_rows(admin, "anonymise") == 1

    disable = act(second_client, rep, "disable", confirm_token(second_client, rep, "disable"))
    assert disable.status_code == 302
    done = act(client, rep, "anonymise", token, confirmation="yes")  # the same token
    assert (done.status_code, done["Location"]) == (302, UPDATED)
    rep.refresh_from_db()
    assert rep.login_name == f"Anonymised user {rep.pk}" and rep.anonymised is True


@pytest.mark.tc("TC-338")
def test_a_disable_and_a_demotion_at_once_leave_one_enabled_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first, second = make_admin("adm"), make_admin("adm2")
    client_first, client_second = admin_client(first), admin_client(second)
    token = confirm_token(client_first, second, "disable")
    # Both requests are through authentication and policy before either runs the guard.
    gate = rendezvous(usermgmt_actions.last_admin_guard)
    monkeypatch.setattr(usermgmt_actions, "last_admin_guard", gate)
    monkeypatch.setattr(usermgmt_views, "last_admin_guard", gate)
    results = run_in_parallel(
        [
            lambda: act(client_first, second, "disable", token),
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
    row = row_of(page.content.decode(), remaining[0].login_name)
    assert "<td>Admin</td>" in row and "<td>Enabled</td>" in row


# --- extra tests (no TC) --------------------------------------------------------------------


def test_the_confirmation_page_names_the_target_and_binds_the_token() -> None:
    admin = make_admin()
    rep = make_user("Reporter", prefix="rep", is_enabled=False)
    client = admin_client(admin)
    sentences = {
        "disable": f"This ends all sessions of {rep.display_name}.",
        "reset-password": "A new temporary password will be shown once.",
        "reset-mfa": "The authenticator and recovery codes of",
        "anonymise": "This cannot be undone.",
    }
    for action, sentence in sentences.items():
        page = client.get(confirm_url(rep, action))
        body = page.content.decode()
        assert page.status_code == 200 and page["Cache-Control"] == "no-store"
        assert rep.display_name in body and rep.login_name in body and sentence in body
        assert f'action="/manage/users/{rep.pk}/{action}"' in body
        assert ('name="confirmation"' in body) is (action == "anonymise")
        assert 'href="/manage/users/"' in body and "Cancel" in body
        row = ActionToken.objects.get(user_id=admin.pk, purpose=action)
        assert row.target_id == rep.pk
    assert token_rows(admin) == 4


def test_the_confirmation_page_refuses_unknown_actions_accounts_and_methods() -> None:
    client = admin_client(make_admin())
    rep = make_user("Reporter", prefix="rep")
    assert client.get("/manage/users/999999/confirm/disable").status_code == 404
    assert client.get(confirm_url(rep, "unlock")).status_code == 404  # not a confirmed action
    assert client.get(confirm_url(rep, "bogus")).status_code == 404
    assert client.post(confirm_url(rep, "disable")).status_code == 405
    assert client.get(f"/manage/users/{rep.pk}/disable").status_code == 405
    assert client.post("/manage/users/999999/disable", {"confirm_token": "x"}).status_code == 404
    assert client.post("/manage/users/999999/enable").status_code == 404
    assert client.post("/manage/users/999999/unlock").status_code == 404
    assert audit_count() == 0


def test_an_admin_cannot_reset_their_own_password_and_it_is_audited() -> None:
    """SEC-100: 403, no password shown, password and sessions unchanged, an access_denied entry."""
    admin = make_admin()
    key = session_for(admin)
    client = admin_client(admin, key=key)
    before = admin.password
    assert client.get(confirm_url(admin, "reset-password")).status_code == 403
    post = act(client, admin, "reset-password", "A" * 22)
    assert post.status_code == 403 and 'id="temp-password"' not in post.content.decode()
    admin.refresh_from_db()
    assert admin.password == before and admin.must_change_password is False
    assert Session.objects.filter(session_key=key).exists()
    entries = AuditLog.objects.filter(
        action="access_denied", target_type="user", target_id=admin.pk
    )
    assert [(e.actor_user_id, e.outcome) for e in entries] == [(admin.pk, "refused")] * 2
    assert audit_count("password_reset") == 0 and token_rows(admin) == 0


def test_a_reset_for_another_account_is_allowed_for_a_second_admin() -> None:
    admin, second = make_admin(), make_admin("adm2")
    client = admin_client(admin)
    password = reset_password(client, second)
    second.refresh_from_db()
    assert verify_password(password, second.password or "")[0] is True
    assert second.must_change_password is True


@pytest.mark.tc("TC-040")
def test_a_password_reset_ends_sessions_and_pending_logins_and_a_busy_slot_keeps_the_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin = make_admin()
    rep = make_user("Reporter", prefix="rep")
    session_for(rep)
    PendingLogin.objects.create(
        token_hash=b"\x01" * 32, user_id=rep.pk, expires_at=timezone.now() + timedelta(minutes=4)
    )
    client = admin_client(admin)
    token = confirm_token(client, rep, "reset-password")

    def busy(password: str) -> str:
        raise SlotsBusy

    original = usermgmt_actions.hash_password
    monkeypatch.setattr(usermgmt_actions, "hash_password", busy)
    refused = act(client, rep, "reset-password", token)
    assert refused.status_code == 429 and refused["Retry-After"]
    assert text("msg.too_many") in refused.content.decode()
    assert token_rows(admin, "reset-password") == 1 and audit_count("password_reset") == 0
    rep.refresh_from_db()
    assert rep.password == shared_hash()

    monkeypatch.setattr(usermgmt_actions, "hash_password", original)
    assert act(client, rep, "reset-password", token).status_code == 200
    assert not Session.objects.filter(user_id=rep.pk).exists()
    assert not PendingLogin.objects.filter(user_id=rep.pk).exists()


def test_an_anonymised_account_has_no_credentials_to_reset() -> None:
    admin = make_admin()
    placeholder = User.objects.create(
        login_name="Anonymised user 5",
        display_name="Anonymised user 5",
        role="Reporter",
        is_enabled=False,
        anonymised=True,
        must_change_password=False,
    )
    client = admin_client(admin)
    for action in ("reset-password", "reset-mfa"):
        assert client.get(confirm_url(placeholder, action)).status_code == 400
        assert act(client, placeholder, action, "A" * 22).status_code == 400
    assert token_rows(admin) == 0 and audit_count() == 0


def test_an_admin_can_disable_themself_when_another_admin_remains() -> None:
    admin, second = make_admin(), make_admin("adm2")
    key = session_for(admin)
    client = admin_client(admin, key=key)
    done = act(client, admin, "disable", confirm_token(client, admin, "disable"))
    assert done.status_code == 302
    admin.refresh_from_db()
    assert admin.is_enabled is False and second.is_enabled is True
    assert not Session.objects.filter(session_key=key).exists()
    after = client.get(LIST)
    assert after.status_code == 302 and after["Location"].startswith("/login")


def test_enable_of_an_enabled_account_changes_nothing_and_unlock_clears_the_lock() -> None:
    admin = make_admin()
    rep = make_user("Reporter", prefix="rep")
    locked = make_user(
        "Reporter",
        prefix="lck",
        failed_login_count=5,
        locked_until=timezone.now() + timedelta(minutes=9),
    )
    client = admin_client(admin)
    assert client.post(f"/manage/users/{rep.pk}/enable").status_code == 302
    assert audit_count("user_enable") == 0
    assert "<td>Locked</td>" in row_of(client.get(LIST).content.decode(), locked.login_name)
    assert login(locked).status_code == 200  # refused while locked
    assert client.post(f"/manage/users/{locked.pk}/unlock").status_code == 302
    locked.refresh_from_db()
    assert (locked.failed_login_count, locked.locked_until) == (0, None)
    entry = AuditLog.objects.get(action="account_unlock")
    assert (entry.actor_user_id, entry.target_id) == (admin.pk, locked.pk)
    assert login(locked).status_code == 302  # the right password now signs in


def test_the_list_offers_each_row_only_the_actions_that_apply() -> None:
    admin = make_admin()
    enabled = make_user("Reporter", prefix="ena")
    disabled = make_user("Reporter", prefix="dis", is_enabled=False)
    locked = make_user("Reporter", prefix="lck", locked_until=timezone.now() + timedelta(minutes=5))
    placeholder = User.objects.create(
        login_name="Anonymised user 7",
        display_name="Anonymised user 7",
        role="Reporter",
        is_enabled=False,
        anonymised=True,
        must_change_password=False,
    )
    body = admin_client(admin).get(LIST).content.decode()

    own = row_of(body, admin.login_name)
    assert "Use Change password" in own and "Not available for your own account" in own
    assert f"/manage/users/{admin.pk}/confirm/disable" in own
    assert "confirm/reset-password" not in own and "confirm/reset-mfa" not in own

    row = row_of(body, enabled.login_name)
    for link in ("confirm/disable", "confirm/reset-password", "confirm/reset-mfa"):
        assert f"/manage/users/{enabled.pk}/{link}" in row
    assert "/enable" not in row and "confirm/anonymise" not in row and "/unlock" not in row

    row = row_of(body, disabled.login_name)
    assert f"/manage/users/{disabled.pk}/enable" in row
    assert f"/manage/users/{disabled.pk}/confirm/anonymise" in row
    assert "confirm/disable" not in row

    assert f"/manage/users/{locked.pk}/unlock" in row_of(body, locked.login_name)

    row = row_of(body, placeholder.login_name)
    for absent in ("/enable", "confirm/", "/unlock"):
        assert absent not in row
    assert f'action="/manage/users/{placeholder.pk}/role"' in row


def test_other_roles_and_anonymous_visitors_are_refused_on_every_new_route() -> None:
    target = make_user("Reporter", prefix="rep")
    routes = [
        ("get", confirm_url(target, "disable")),
        ("post", f"/manage/users/{target.pk}/disable"),
        ("post", f"/manage/users/{target.pk}/enable"),
        ("post", f"/manage/users/{target.pk}/reset-password"),
        ("post", f"/manage/users/{target.pk}/reset-mfa"),
        ("post", f"/manage/users/{target.pk}/unlock"),
        ("post", f"/manage/users/{target.pk}/anonymise"),
    ]
    for role in ("Reporter", "Triager"):
        user = make_user(role, prefix="other")
        client = signed_in_client(user, raise_request_exception=False)
        before = audit_count("access_denied")
        for method, path in routes:
            assert getattr(client, method)(path, {"confirm_token": "x"}).status_code == 403
        assert audit_count("access_denied") == before + len(routes)
    for method, path in routes:
        stale = new_client()  # D-17 / VD-17: a session cookie whose row is gone (expired)
        stale.cookies["__Host-sessionid"] = "stale" * 8
        response = getattr(stale, method)(path)
        assert response.status_code == 302 and response["Location"].startswith("/login?")
    target.refresh_from_db()
    assert target.is_enabled is True and target.password == shared_hash()


def test_a_post_without_a_csrf_token_is_refused_and_changes_nothing() -> None:
    """The control that the ``{% csrf_token %}`` markers of the row forms stand for."""
    admin = make_admin()
    rep = make_user("Reporter", prefix="rep")
    off = make_user("Reporter", prefix="off", is_enabled=False)
    key = session_for(admin)
    client = signed_in_client(
        admin, key=key, enforce_csrf_checks=True, raise_request_exception=False
    )
    for action, target in (
        ("disable", rep),
        ("reset-password", rep),
        ("reset-mfa", rep),
        ("anonymise", off),
        ("enable", off),
        ("unlock", rep),
    ):
        response = client.post(f"/manage/users/{target.pk}/{action}", {"confirm_token": "x"})
        assert response.status_code == 403, action
    rep.refresh_from_db()
    off.refresh_from_db()
    assert rep.is_enabled and rep.password == shared_hash()
    assert off.is_enabled is False and off.anonymised is False
    assert audit_count() == 0
    # With the token of the page the same request goes through.
    page_token = csrf_token_of(client.get(LIST).content.decode())
    accepted = post_with_csrf(client, f"/manage/users/{off.pk}/enable", page_token)
    assert accepted.status_code == 302


def test_a_refused_anonymise_under_htmx_is_a_fragment_and_keeps_the_token() -> None:
    admin = make_admin()
    rep = make_user("Reporter", prefix="rep", is_enabled=False)
    client = admin_client(admin)
    token = confirm_token(client, rep, "anonymise")
    response = client.post(
        f"/manage/users/{rep.pk}/anonymise", {"confirm_token": token}, HTTP_HX_REQUEST="true"
    )
    assert response.status_code == 400 and response["X-Error-Fragment"] == "1"
    assert escape(text("msg.confirm_tick")) in response.content.decode()
    assert token_rows(admin, "anonymise") == 1


def test_a_failure_after_the_anonymise_consume_leaves_the_account_and_no_ledger_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import privacy.service as service

    admin = make_admin()
    rep = make_user("Reporter", prefix="rep", is_enabled=False)
    client = admin_client(admin)
    token = confirm_token(client, rep, "anonymise")

    def failure(user: Any) -> int:
        raise RuntimeError("forced failure inside the anonymisation")

    monkeypatch.setattr(service, "revoke_all", failure)
    failed = act(client, rep, "anonymise", token, confirmation="yes")
    assert failed.status_code == 500
    rep.refresh_from_db()
    assert rep.anonymised is False and rep.password is not None
    assert ledger.read_all() == [] and token_rows(admin, "anonymise") == 1
    assert audit_count("anonymise") == 0


def test_a_ledger_that_cannot_be_written_does_not_undo_the_anonymisation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import privacy.service as service

    def broken(user_id: int) -> None:
        raise OSError("ledger volume is not writable")

    monkeypatch.setattr(service.ledger, "append", broken)
    admin = make_admin()
    rep = make_user("Reporter", prefix="rep", is_enabled=False)
    client = admin_client(admin)
    done = act(
        client, rep, "anonymise", confirm_token(client, rep, "anonymise"), confirmation="yes"
    )
    assert done.status_code == 302
    rep.refresh_from_db()
    assert rep.anonymised is True and audit_count("anonymise") == 1
