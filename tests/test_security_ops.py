"""Phase 5 security tests of maintenance, the ledger and the restore commands (batch 3).

TC-150, TC-151, TC-166, TC-167, TC-168, TC-170 and TC-171. The retention jobs must not delete
what they must keep and must not follow a bad row out of the attachment root; the anonymisation
ledger must hold nothing but an ID and a date and survive a restore and a prune; the restore
gate must stay closed, and nothing may be applied, until the operator types the confirmation.
The audit log is not trusted after a restore: forged rows and promotions are listed and never
applied. They need MariaDB, so they run in CI (CD-01) and are deselected locally with
``-m "not db"``. Every value is generated.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from django.db import DatabaseError, connection, connections
from django.test import Client
from django.utils import timezone

from accounts import recovery
from accounts.models import RecoveryCode, User
from accounts_support import (
    make_user,
    new_client,
    session_for,
    shared_password,
    signed_in_client,
    text,
)
from admin_support import UPDATED, act, admin_client, confirm_token, make_admin
from attachments import files
from attachments.models import Attachment, PurgeQueueEntry
from attachments_support import stored
from audit import OPERATOR, record
from audit.models import AuditLog
from items.models import Item
from items_support import ensure_levels, make_item
from maintenance_support import OPS_ALIAS, queue_row, run_command, write_final
from ops_support import read_rows, set_rows, wsgi_get
from privacy import anonymise, ledger
from route_support import routed_urls, routes
from sessions_app.models import Session

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
    pytest.mark.urls("urls_accounts"),
]

SRC = Path(__file__).resolve().parent.parent / "src"
LEDGER_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


@pytest.fixture(autouse=True)
def priority_levels(transactional_db: None) -> None:
    ensure_levels()


@pytest.fixture
def volume(settings: Any, tmp_path: Path) -> Path:
    root = tmp_path / "attachments"
    (root / "incoming").mkdir(parents=True)
    settings.TRACKER_ATTACHMENT_ROOT = str(root)
    return root


def client_for(user: User, **kwargs: Any) -> Client:
    return signed_in_client(user, raise_request_exception=False, **kwargs)


def get(path: str) -> Any:
    return new_client(raise_request_exception=False).get(path)


def body_of(response: Any) -> str:
    return str(response.content.decode())


def anonymise_by_admin(adm_client: Client, person: User) -> None:
    """Disable and anonymise through the Admin routes, as a person would."""
    act(adm_client, person, "disable", confirm_token(adm_client, person, "disable"))
    done = act(
        adm_client,
        person,
        "anonymise",
        confirm_token(adm_client, person, "anonymise"),
        confirmation="yes",
    )
    assert (done.status_code, done["Location"]) == (302, UPDATED)


# --- TC-150 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-150")
@pytest.mark.usefixtures("maintenance_accounts")
def test_no_delete_route_exists_and_a_removed_file_goes_after_48_hours(
    clock: Any, volume: Path, settings: Any, tmp_path: Path
) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    settings.TRACKER_PROXY_LOG_DIR = str(logs)
    owner, adm = make_user("Reporter", prefix="owner"), make_admin()
    old = clock.current - timedelta(days=400)  # older than 12 months
    items = [make_item(owner, created_at=old) for _ in range(3)]
    live = [stored(item, owner) for item in items]
    doomed, _ = stored(items[0], owner)
    client = client_for(adm)
    assert client.post(f"/items/{items[0].pk}/attachments/{doomed.pk}/remove").status_code == 302
    doomed_path = files.final_path(doomed.uuid, doomed.format_code)
    assert doomed_path.exists() and PurgeQueueEntry.objects.count() == 1

    def run_all() -> None:
        for name in ("prune_audit", "prune_ops", "purge_removed_attachments", "purge_proxy_logs"):
            code, _, err = run_command(name)
            assert code == 0, (name, err)

    def nothing_else_lost() -> None:
        assert Item.objects.count() == 3
        assert Attachment.objects.filter(removed_at__isnull=True).count() == 3
        assert all(files.final_path(a.uuid, a.format_code).exists() for a, _ in live)

    # No route deletes an item or an attachment: DELETE and a POST to a delete URL are refused.
    assert [route for _, route in routes() if "delete" in route] == []
    ids = {"item_id": str(items[0].pk), "att_id": str(doomed.pk), "user_id": str(owner.pk)}
    for _, url in routed_urls({**ids, "action": "disable"}):
        if url.startswith("/items/"):
            assert client.delete(url).status_code in {404, 405}, url
    for path in (f"/items/{items[0].pk}/delete", f"/items/{items[0].pk}/remove"):
        assert client.post(path).status_code == 404, path
    run_all()
    nothing_else_lost()

    clock.advance(hours=47)
    run_all()
    assert doomed_path.exists() and PurgeQueueEntry.objects.count() == 1  # still queued at 47 h
    nothing_else_lost()
    clock.advance(hours=2)  # 49 h after the removal
    run_all()
    assert not doomed_path.exists() and PurgeQueueEntry.objects.count() == 0
    nothing_else_lost()


# --- TC-151 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-151")
@pytest.mark.usefixtures("maintenance_accounts")
def test_bad_queue_rows_are_kept_and_the_maint_account_is_confined(
    clock: Any, volume: Path, tmp_path: Path, settings: Any
) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    settings.TRACKER_PROXY_LOG_DIR = str(logs)
    old = clock.current - timedelta(hours=50)
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"precious")
    escaped = uuid.uuid4()  # a queue row whose path leaves the attachment root by a link
    link_path = files.final_path(escaped, 1)
    link_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        link_path.symlink_to(outside)
    except OSError:
        pytest.skip("this system cannot create symbolic links")
    not_v4 = uuid.uuid1()  # a name that is not a version 4 uuid
    good = uuid.uuid4()
    good_path = write_final(good, 1)
    bad_rows = [queue_row(old, token=not_v4), queue_row(old, token=escaped)]
    queue_row(old, token=good)

    code, out, err = run_command("purge_removed_attachments")
    assert code == 1 and "2 bad rows" in out
    for row in bad_rows:
        assert f"queue row {row.pk} does not follow the path rules" in err
    assert str(not_v4) not in out + err and str(escaped) not in out + err
    assert not good_path.exists()  # only the valid row was purged
    assert outside.read_bytes() == b"precious" and link_path.is_symlink()
    assert sorted(PurgeQueueEntry.objects.values_list("pk", flat=True)) == sorted(
        row.pk for row in bad_rows
    )
    assert run_command("purge_proxy_logs")[0] == 0

    # The maint account is refused on the application schema.
    schema = connection.settings_dict["NAME"]
    for statement in (
        f"SELECT COUNT(*) FROM `{schema}`.`user_account`",  # noqa: S608 - the test schema name
        f"DELETE FROM `{schema}`.`item`",  # noqa: S608
    ):
        with pytest.raises(DatabaseError), connections[OPS_ALIAS].cursor() as cursor:
            cursor.execute(statement)

    # The maintenance settings hold no application secret and no application account.
    settings_text = (SRC / "tracker" / "settings_maint.py").read_text("utf-8")
    for secret in (
        "DJANGO_SECRET_KEY",
        "APP_ENCRYPTION_KEY",
        "RECOVERY_CODE_KEY",
        "DB_APP_PASSWORD",
        "DB_MIGRATE_PASSWORD",
        "DB_ROOT_PASSWORD",
    ):
        assert secret not in settings_text, secret
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DJANGO_", "DB_", "TRACKER_"))}
    for name in ("maint", "retention"):
        (tmp_path / name).write_text("generated-" + name + "-value", encoding="utf-8")
    env.update(
        DJANGO_SETTINGS_MODULE="tracker.settings_maint",
        PYTHONPATH=str(SRC),
        DB_MAINT_PASSWORD_FILE=str(tmp_path / "maint"),
        DB_AUDIT_RETENTION_PASSWORD_FILE=str(tmp_path / "retention"),
    )
    probe = (
        "import json\nfrom django.conf import settings\n"
        "from django.core.exceptions import ImproperlyConfigured\n"
        "try:\n    settings.SECRET_KEY\n    key = True\n"
        "except ImproperlyConfigured:\n    key = False\n"
        "print(json.dumps({'users': sorted(d['USER'] for d in settings.DATABASES.values()),"
        " 'key': key}))\n"
    )
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-c", probe],
        cwd=SRC,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"users": ["audit_retention", "maint"], "key": False}


# --- TC-166 and TC-167: the ledger and a restore of an older backup ----------------------------

RESTORED_FIELDS = (
    "login_name",
    "display_name",
    "role",
    "is_enabled",
    "must_change_password",
    "temp_password_expires_at",
    "password",
    "failed_login_count",
    "locked_until",
    "totp_secret_enc",
    "totp_pending_enc",
    "last_totp_step",
    "anonymised",
)


def backup_of(user: User) -> dict[str, Any]:
    """The account row as an older backup holds it."""
    return dict(User.objects.filter(pk=user.pk).values(*RESTORED_FIELDS).get())


def restore_row(user: User, backup: dict[str, Any]) -> None:
    """Put the older row back, as a restore of the database does (the ledger is not restored)."""
    User.objects.filter(pk=user.pk).update(**backup)


def dump_has(*needles: str) -> list[str]:
    """The tables of the three schemas whose rows hold any of the needles."""
    hits = []
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT table_schema, table_name FROM information_schema.tables "
            "WHERE table_type = 'BASE TABLE' "
            "AND table_schema IN (DATABASE(), 'tracker_ops', 'tracker_audit')"
        )
        tables = list(cursor.fetchall())
        for schema, name in tables:
            cursor.execute(f"SELECT * FROM `{schema}`.`{name}`")  # noqa: S608 - names from the server
            joined = "\n".join(
                bytes(v).decode("latin-1") if isinstance(v, bytes | memoryview) else str(v)
                for row in cursor.fetchall()
                for v in row
            )
            if any(needle in joined for needle in needles):
                hits.append(f"{schema}.{name}")
    return hits


@pytest.mark.tc("TC-166")
@pytest.mark.usefixtures("maintenance_accounts")
def test_the_ledger_holds_id_and_date_and_survives_restore_and_prune(
    ledger_file: Path, restore_command: Any
) -> None:
    adm = make_admin()
    person = make_user("Reporter", prefix="jane.ledger", totp=True)
    User.objects.filter(pk=person.pk).update(display_name="Jane Ledger")
    User.objects.filter(pk=person.pk).update(is_enabled=False)
    backup = backup_of(person)  # the older backup, before the anonymisation
    anonymise_by_admin(admin_client(adm), person)

    raw = ledger_file.read_bytes()
    lines = [json.loads(line) for line in raw.decode().splitlines() if line.strip()]
    assert len(lines) == 1 and set(lines[0]) == {"user_id", "date"}
    assert lines[0]["user_id"] == person.pk and LEDGER_DATE.match(lines[0]["date"])
    assert "jane.ledger" not in raw.decode() and "Jane Ledger" not in raw.decode()

    restore_row(person, backup)  # restore the older backup into the database
    assert User.objects.get(pk=person.pk).login_name.startswith("jane.ledger")
    assert ledger_file.read_bytes() == raw  # the restore does not touch the ledger
    code, _, err = run_command("prune_audit")  # and neither does the prune
    assert code == 0, err
    assert ledger_file.read_bytes() == raw

    set_rows(restore_state="pending", restore_reason="manual")  # the operator's review follows
    code, out, err = restore_command("post_restore", answer="apply")
    assert code == 0, err
    assert ledger_file.read_bytes() == raw  # replayed from the ledger, no second line


@pytest.mark.tc("TC-167")
def test_an_older_backup_holds_the_gate_until_post_restore_and_the_name_is_gone(
    ledger_file: Path, restore_command: Any
) -> None:
    adm = make_admin()
    person = make_user("Reporter", prefix="jane.restore", totp=True)
    User.objects.filter(pk=person.pk).update(display_name="Jane Restore", is_enabled=False)
    backup = backup_of(person)  # backup B, taken before the anonymisation
    anonymise_by_admin(admin_client(adm), person)
    placeholder = f"Anonymised user {person.pk}"
    restore_row(person, backup)  # B is restored into the scratch database

    code, out, err = restore_command("begin_restore")
    assert code == 0, err
    for path in ("/login", "/items/", "/", "/manage/status", f"/items/{1}/"):
        assert get(path).status_code == 503, path
    assert wsgi_get("/healthz") == ("200 OK", b"ok")
    # A wrong confirmation changes nothing: the gate stays closed and the old name stays in B.
    code, _, _ = restore_command("post_restore", answer="not apply")
    assert code == 1 and get("/login").status_code == 503
    assert User.objects.get(pk=person.pk).login_name.startswith("jane.restore")

    code, out, err = restore_command("post_restore", answer="apply")
    assert code == 0, err
    assert get("/login").status_code == 200  # the gate is open again
    person.refresh_from_db()
    assert (person.login_name, person.display_name) == (placeholder, placeholder)
    assert person.password is None and person.totp_secret_enc is None
    assert person.anonymised is True and person.is_enabled is False and person.role == "Reporter"
    assert dump_has("jane.restore", "Jane Restore") == []  # the old names are gone everywhere
    refused = new_client().post(
        "/login", {"login_name": backup["login_name"], "password": shared_password()}
    )
    assert refused.status_code == 200 and text("msg.login_failed") in body_of(refused)


# --- TC-168 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-168")
def test_a_foreign_ledger_line_holds_the_gate_and_nothing_is_applied_without_confirmation(
    ledger_file: Path, restore_command: Any
) -> None:
    # The app was killed between the commit of an anonymisation and the ledger write.
    killed = make_user("Reporter", prefix="killed", is_enabled=False)
    anonymise(killed, OPERATOR, append_to_ledger=False)
    assert ledger.read_all() == []
    result = ledger.reconcile_on_start()
    assert result.appended == [int(killed.pk)] and not result.unreviewed
    assert [user_id for user_id, _ in ledger.read_all()] == [int(killed.pk)]
    assert read_rows()["ledger_review"] == "reviewed" and get("/login").status_code == 200

    # A ledger line for an account that was never anonymised.
    foreign = make_user("Reporter", prefix="foreign")
    ledger.append(int(foreign.pk))
    result = ledger.reconcile_on_start()
    rows = read_rows()
    assert result.unreviewed and rows["ledger_review"] == "unreviewed"
    assert rows["restore_reason"] != "ledger" and rows["restore_reason"] == "none"
    assert rows["restore_state"] == "clear"
    assert get("/login").status_code == 503  # held until it is reviewed

    def untouched() -> bool:
        row = User.objects.get(pk=foreign.pk)
        return bool(row.is_enabled and not row.anonymised and row.password is not None)

    # post_restore without the typed confirmation applies nothing.
    for answer in ("no", "", "yes please"):
        code, _, err = restore_command("post_restore", answer=answer)
        assert code == 1 and "Cancelled" in err, answer
        assert untouched() and read_rows()["ledger_review"] == "unreviewed"
        assert get("/login").status_code == 503
    code, _, _ = restore_command("post_restore", "--skip-replay")
    assert code == 0 and untouched() and read_rows()["ledger_review"] == "unreviewed"
    assert get("/login").status_code == 503

    # The control: the typed confirmation applies the line and opens the gate.
    code, _, err = restore_command("post_restore", answer="apply")
    assert code == 0, err
    foreign.refresh_from_db()
    assert foreign.anonymised and not foreign.is_enabled
    assert read_rows()["ledger_review"] == "reviewed" and get("/login").status_code == 200


# --- TC-170 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-170")
def test_post_restore_replays_only_the_rights_removing_events(
    ledger_file: Path, restore_command: Any
) -> None:
    actor = make_admin()
    forger = make_user("Reporter", prefix="forger")
    a = make_user("Reporter", prefix="disable")
    b = make_user("Admin", prefix="demote", totp=True)
    c = make_user("Triager", prefix="mfa", totp=True)
    d = make_user("Reporter", prefix="pwreset")
    e = make_user("Reporter", prefix="recovery", totp=True)
    f = make_user("Reporter", prefix="promote")
    g = make_user("Reporter", prefix="reenable", is_enabled=False)
    h = make_user("Reporter", prefix="forged")
    for user in (c, e):
        recovery.issue(user)
    session_for(a)
    session_for(e)
    queue_row(timezone.now(), token=uuid.uuid4())
    queue_row(timezone.now(), token=uuid.uuid4())

    # The events that are newer than the restored data, and rows nobody should trust.
    record("user_disable", actor, ("user", int(a.pk)))
    record("role_change", actor, ("user", int(b.pk)), detail=["role_reporter"])
    record("mfa_reset", actor, ("user", int(c.pk)))
    record("password_reset", actor, ("user", int(d.pk)))
    record("recovery_code_used", e, ("user", int(e.pk)))
    record("role_change", actor, ("user", int(f.pk)), detail=["role_admin"])  # a promotion
    record("user_enable", actor, ("user", int(g.pk)))  # a re-enable
    record("role_change", forger, ("user", int(h.pk)), detail=["role_admin"])  # a forged row
    newer = list(AuditLog.objects.order_by("id").values_list("id", flat=True))[-8:]
    set_rows(restore_state="pending", restore_reason="manual")

    code, out, err = restore_command("post_restore", answer="apply")
    assert code == 0, err
    assert out.splitlines()[0] == "Restore reason: manual"
    assert "Deleted 2 sessions and 2 rows of the purge queue." in out
    for number in newer:  # the printed list shows every newer event
        assert f"  audit {number} " in out, number
    assert Session.objects.count() == 0 and PurgeQueueEntry.objects.count() == 0

    # Only the rights-removing events are replayed.
    assert User.objects.get(pk=a.pk).is_enabled is False
    assert User.objects.get(pk=b.pk).role == "Reporter"
    c.refresh_from_db()
    assert c.totp_secret_enc is None and RecoveryCode.objects.filter(user_id=c.pk).count() == 0
    d.refresh_from_db()
    assert d.must_change_password is True and d.temp_password_expires_at is not None
    refused = new_client().post(
        "/login", {"login_name": d.login_name, "password": shared_password()}
    )
    assert refused.status_code == 200 and text("msg.login_failed") in body_of(refused)
    assert RecoveryCode.objects.filter(user_id=e.pk, used_at__isnull=True).count() == 0
    # The promotion, the re-enable and the forged row are listed and not applied.
    assert User.objects.get(pk=f.pk).role == "Reporter"
    assert User.objects.get(pk=g.pk).is_enabled is False
    assert User.objects.get(pk=h.pk).role == "Reporter"
    assert "promotion to Admin: listed, never applied" in out
    assert "never replayed: a re-enable gives rights" in out
    assert "Applied 5 item(s), skipped 3." in out
    finished = list(AuditLog.objects.filter(action="restore_post", outcome="success"))
    refused_items = list(AuditLog.objects.filter(action="restore_post", outcome="refused"))
    assert len(finished) == 1
    assert sorted(entry.target_id for entry in refused_items) == sorted(
        [int(f.pk), int(g.pk), int(h.pk)]
    )


# --- TC-171 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-171")
def test_a_wrong_confirmation_or_skip_replay_applies_nothing(
    ledger_file: Path, restore_command: Any
) -> None:
    actor = make_admin()
    disabled_by_event = make_user("Reporter", prefix="ev1")
    reset_by_event = make_user("Triager", prefix="ev2", totp=True)
    recovery.issue(reset_by_event)
    record("user_disable", actor, ("user", int(disabled_by_event.pk)))
    record("mfa_reset", actor, ("user", int(reset_by_event.pk)))
    set_rows(restore_state="pending", restore_reason="manual")

    def state() -> tuple[Any, ...]:
        first = User.objects.get(pk=disabled_by_event.pk)
        second = User.objects.get(pk=reset_by_event.pk)
        return (
            first.is_enabled,
            second.totp_secret_enc is not None,
            RecoveryCode.objects.filter(user_id=second.pk).count(),
            AuditLog.objects.filter(
                actor_type="operator", action__in=["user_disable", "mfa_reset_operator"]
            ).count(),
        )

    before = state()
    assert before == (True, True, 10, 0)

    code, out, _ = restore_command("post_restore", "--skip-replay")
    assert code == 0 and "nothing was applied" in out
    assert state() == before
    assert read_rows()["restore_state"] == "pending" and get("/login").status_code == 503

    for answer in ("yes please", "APPLY", "apply now", "", "y"):
        code, _, err = restore_command("post_restore", answer=answer)
        assert code == 1 and "Cancelled" in err, repr(answer)
        assert state() == before, repr(answer)
        assert read_rows()["restore_state"] == "pending" and get("/login").status_code == 503

    # Only the operator clears it: the typed "skip" ends the review with nothing applied.
    code, _, err = restore_command("post_restore", answer="skip")
    assert code == 0, err
    assert state() == before and read_rows()["restore_state"] == "clear"
    assert get("/login").status_code == 200
