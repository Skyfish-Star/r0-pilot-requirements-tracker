"""INC-12 tests: the maintenance jobs (API-038 to API-040; MOD-013, DAT-006, DAT-008 to DAT-015).

TC-246, TC-306, TC-307, TC-308 and TC-327 are the planned cases; the other tests have no TC and
check what the jobs build around them (the boundary of each retention rule, the grants, the queue
rules, the lock between two runs). They need MariaDB, so they run in CI (CD-01) and are
deselected locally with ``-m "not db"``. The file rules without a database are in
``test_maintenance_units.py``.

Every job runs through ``maintenance_accounts``: the jobs connect as throw-away accounts that hold
exactly the grants of ``maint`` (SELECT and DELETE on ``tracker_ops``) and ``audit_retention``
(SELECT and DELETE on ``tracker_audit``), so a statement the real account could not run is
refused here too. The clock is frozen with the ``clock`` fixture; nothing waits. The two-runs
test is made deterministic with events: the first run is held at the start of its first row while
the second one runs. Every value is generated.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import threading
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from django.db import DatabaseError, connection, connections, transaction
from django.test.utils import CaptureQueriesContext

from accounts.models import LoginFailure, LoginThrottle, PendingLogin
from accounts_support import Clock, make_user, signed_in_client
from admin_support import make_admin
from attachments import files, imgclient, quota
from attachments.models import PurgeQueueEntry, UploadAttempt
from attachments_support import Background, WorkerStub, files_under, png, upload
from audit.models import AuditLog
from items_support import ensure_levels, make_item
from maintenance import purge
from maintenance.management.commands import prune_ops
from maintenance_support import (
    AUDIT_ALIAS,
    OPS_ALIAS,
    queue_row,
    run_command,
    write_final,
)
from sessions_app.models import ActionToken, Session
from sessions_app.tokens import consume_token, issue_token

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
    pytest.mark.urls("urls_accounts"),
]


@pytest.fixture
def volume(settings: Any, tmp_path: Path) -> Path:
    """A temporary attachment root with its ``incoming`` folder."""
    root = tmp_path / "attachments"
    (root / "incoming").mkdir(parents=True)
    settings.TRACKER_ATTACHMENT_ROOT = str(root)
    return root


def token_hash(label: str) -> str:
    return hashlib.sha256(label.encode()).hexdigest()


def action_token(label: str, user_id: int, expires_at: Any) -> ActionToken:
    return ActionToken.objects.create(
        token_hash=token_hash(label),
        user_id=user_id,
        purpose="new_user",
        target_id=None,
        created_at=expires_at - timedelta(minutes=5),
        expires_at=expires_at,
    )


def age_part(path: Path, clock: Clock, seconds: float) -> Path:
    stamp = clock.current.timestamp() - seconds
    os.utime(path, (stamp, stamp))
    return path


# --- prune_ops (API-039) ------------------------------------------------------------------


@pytest.mark.tc("TC-306")
@pytest.mark.usefixtures("maintenance_accounts")
def test_prune_ops_deletes_an_expired_action_token_and_keeps_a_live_one(clock: Clock) -> None:
    now = clock.current
    action_token("expired", 1, now - timedelta(seconds=1))
    action_token("live", 2, now + timedelta(seconds=1))
    code, out, err = run_command("prune_ops")
    assert code == 0 and err == "" and "Deleted 1 action tokens." in out
    assert list(ActionToken.objects.values_list("token_hash", flat=True)) == [token_hash("live")]


@pytest.mark.tc("TC-307")
@pytest.mark.usefixtures("maintenance_accounts")
def test_prune_ops_deletes_an_upload_attempt_over_an_hour_old_and_keeps_a_newer_one(
    clock: Clock,
) -> None:
    now = clock.current
    old = UploadAttempt.objects.create(user_id=1, attempted_at=now - timedelta(hours=1, seconds=1))
    new = UploadAttempt.objects.create(
        user_id=1, attempted_at=now - timedelta(hours=1) + timedelta(seconds=1)
    )
    code, out, _ = run_command("prune_ops")
    assert code == 0 and "Deleted 1 upload attempts." in out
    assert list(UploadAttempt.objects.values_list("pk", flat=True)) == [new.pk]
    assert not UploadAttempt.objects.filter(pk=old.pk).exists()


@pytest.mark.tc("TC-327")
@pytest.mark.usefixtures("maintenance_accounts")
def test_prune_ops_removes_each_table_just_beyond_its_limit_and_keeps_the_row_just_inside(
    clock: Clock,
) -> None:
    now = clock.current
    second = timedelta(seconds=1)
    day = timedelta(hours=24)
    five = timedelta(minutes=5)
    keys = {"gone": secrets.token_hex(16), "kept": secrets.token_hex(16)}
    Session.objects.create(session_key=keys["gone"], session_data="x", expire_date=now - second)
    Session.objects.create(session_key=keys["kept"], session_data="x", expire_date=now + second)
    for label, expires in (("gone", now - second), ("kept", now + second)):
        PendingLogin.objects.create(
            token_hash=hashlib.sha256(label.encode()).digest(),
            user_id=1,
            created_at=expires - five,
            expires_at=expires,
        )
    LoginFailure.objects.create(address=b"\x7f\x00\x00\x01", failed_at=now - day - second)
    LoginFailure.objects.create(address=b"\x7f\x00\x00\x02", failed_at=now - day + second)
    LoginThrottle.objects.create(address=b"\x7f\x00\x00\x01", blocked_until=now - day - second)
    LoginThrottle.objects.create(address=b"\x7f\x00\x00\x02", blocked_until=now - day + second)

    code, out, err = run_command("prune_ops")
    assert code == 0 and err == ""
    for label in ("sessions", "pending logins", "login failures", "login throttles"):
        assert f"Deleted 1 {label}." in out
    assert list(Session.objects.values_list("session_key", flat=True)) == [keys["kept"]]
    assert list(PendingLogin.objects.values_list("token_hash", flat=True)) == [
        hashlib.sha256(b"kept").digest()
    ]
    assert [bytes(a) for a in LoginFailure.objects.values_list("address", flat=True)] == [
        b"\x7f\x00\x00\x02"
    ]
    assert [bytes(a) for a in LoginThrottle.objects.values_list("address", flat=True)] == [
        b"\x7f\x00\x00\x02"
    ]
    assert (
        Session.objects.count()
        + PendingLogin.objects.count()
        + LoginFailure.objects.count()
        + LoginThrottle.objects.count()
    ) == 4


@pytest.mark.tc("TC-308")
@pytest.mark.usefixtures("maintenance_accounts")
def test_no_statement_updates_an_action_token_or_an_upload_attempt(
    settings: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, volume: Path
) -> None:
    locks = tmp_path / "locks"
    locks.mkdir()
    settings.TRACKER_UPLOAD_LOCK_DIR = str(locks)
    monkeypatch.setattr(quota, "free_bytes", lambda: 50_000_000_000)
    monkeypatch.setattr(imgclient, "process", WorkerStub())
    ensure_levels()
    admin, reporter = make_admin(), make_user("Reporter", prefix="rep")
    item = make_item(reporter)
    client = signed_in_client(reporter, raise_request_exception=False)

    with (
        CaptureQueriesContext(connection) as app_side,
        CaptureQueriesContext(connections[OPS_ALIAS]) as maint_side,
    ):
        value = issue_token(admin, "new_user")
        with transaction.atomic():
            consume_token(admin, "new_user", None, value)
        accepted = upload(client, item, png())
        refused = upload(client, item, b"this is not an image")
        code, _, _ = run_command("prune_ops")
    assert code == 0 and accepted.status_code == 302 and refused.status_code == 400

    statements = [q["sql"] for q in (*app_side.captured_queries, *maint_side.captured_queries)]

    def verb(sql: str) -> str:
        return sql.lstrip().split(None, 1)[0].upper()

    def on(table: str, which: str) -> list[str]:
        return [s for s in statements if verb(s) == which and table in s]

    for table in ("action_token", "upload_attempt"):
        assert on(table, "UPDATE") == [], table
    # The capture saw the traffic it is meant to judge (so an empty list means something).
    assert len(on("action_token", "INSERT")) == 1
    assert len(on("action_token", "DELETE")) >= 3  # issue (replace), consume, prune
    assert len(on("upload_attempt", "INSERT")) == 2  # one accepted and one refused attempt
    assert len(on("upload_attempt", "DELETE")) >= 1  # prune
    assert UploadAttempt.objects.filter(user_id=reporter.pk).count() == 2


@pytest.mark.usefixtures("maintenance_accounts")
def test_a_second_prune_ops_run_while_one_is_working_does_nothing(clock: Clock) -> None:
    action_token("expired", 1, clock.current - timedelta(seconds=1))
    entered, release = (threading.Event(), threading.Event())
    real = prune_ops.delete_in_batches

    def held(*args: Any, **kwargs: Any) -> int:
        entered.set()
        assert release.wait(30)
        return real(*args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(prune_ops, "delete_in_batches", held)
        first = Background(lambda: run_command("prune_ops"))
        first.wait_for(entered)
        code, out, _ = run_command("prune_ops")  # while the first run holds the lock
        assert code == 0 and "Another run of prune_ops is working" in out
        assert ActionToken.objects.count() == 1  # the second run deleted nothing
        release.set()
        assert first.result()[0] == 0
    assert ActionToken.objects.count() == 0
    again = run_command("prune_ops")  # the lock was released
    assert again[0] == 0 and "Another run" not in again[1]


# --- prune_audit (API-038) ----------------------------------------------------------------


@pytest.mark.tc("TC-157", "TC-161")
@pytest.mark.usefixtures("maintenance_accounts")
def test_prune_audit_deletes_entries_over_365_days_old_and_keeps_newer_ones(clock: Clock) -> None:
    now = clock.current

    def entry(age: timedelta, action: str) -> AuditLog:
        return AuditLog.objects.create(
            occurred_at=now - age,
            actor_type="user",
            actor_user_id=1,
            action=action,
            outcome="success",
        )

    gone = entry(timedelta(days=366), "item_edit")
    gone_item = entry(timedelta(days=365, seconds=1), "item_create")
    kept = entry(timedelta(days=364), "item_edit")
    edge = entry(timedelta(days=365), "status_change")  # exactly 365 days: not older than 365 days
    code, out, err = run_command("prune_audit")
    assert code == 0 and err == "" and "Deleted 2 audit entries older than 365 days." in out
    assert sorted(AuditLog.objects.values_list("pk", flat=True)) == sorted([kept.pk, edge.pk])
    assert not AuditLog.objects.filter(pk__in=[gone.pk, gone_item.pk]).exists()
    assert AuditLog.objects.filter(action="prune_audit").count() == 0  # the count is not audited


def test_the_job_accounts_hold_only_select_and_delete(maintenance_accounts: None) -> None:
    ops, audit_account = connections[OPS_ALIAS], connections[AUDIT_ALIAS]
    refused = [
        (
            ops,
            "INSERT INTO `tracker_ops`.`upload_attempt` (user_id, attempted_at) VALUES (1, NOW())",
        ),
        (ops, "UPDATE `tracker_ops`.`upload_attempt` SET user_id = 2"),
        (ops, "DELETE FROM `tracker_audit`.`audit_log`"),
        (ops, "SELECT COUNT(*) FROM `tracker_audit`.`audit_log`"),
        (audit_account, "DELETE FROM `tracker_ops`.`upload_attempt`"),
        (audit_account, "UPDATE `tracker_audit`.`audit_log` SET outcome = 'refused'"),
    ]
    for account, statement in refused:
        with pytest.raises(DatabaseError), account.cursor() as cursor:
            cursor.execute(statement)
    with ops.cursor() as cursor:
        cursor.execute("DELETE FROM `tracker_ops`.`upload_attempt` WHERE id < 0")
    with audit_account.cursor() as cursor:
        cursor.execute("DELETE FROM `tracker_audit`.`audit_log` WHERE id < 0")


# --- purge_removed_attachments (API-040) --------------------------------------------------


@pytest.mark.tc("TC-246")
@pytest.mark.usefixtures("maintenance_accounts")
def test_the_incoming_sweep_deletes_part_files_over_an_hour_old_and_nothing_else(
    clock: Clock, volume: Path
) -> None:
    incoming = volume / "incoming"

    def part(seconds: float, name: str | None = None) -> Path:
        path = incoming / (name or f"{uuid.uuid4()}.part")
        path.write_bytes(b"part")
        return age_part(path, clock, seconds)

    young = part(59 * 60 + 59)
    over = part(60 * 60 + 1)
    old = part(3 * 3600)
    notes = part(3 * 3600, "notes.txt")
    live = age_part(write_final(uuid.uuid4(), 1, b"image"), clock, 400 * 86400)

    code, out, err = run_command("purge_removed_attachments")
    assert code == 0 and err == "" and "2 staging files" in out
    assert not over.exists() and not old.exists()
    assert young.exists() and notes.exists() and live.exists()
    assert files_under(volume) == sorted(
        [
            f"incoming/{young.name}",
            "incoming/notes.txt",
            live.relative_to(volume).as_posix(),
        ]
    )


def test_a_due_row_deletes_its_file_and_the_row_in_one_commit(
    clock: Clock, volume: Path, maintenance_accounts: None
) -> None:
    now = clock.current
    due, edge, young = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    other = uuid.uuid4()
    paths = {
        name: write_final(token, code)
        for name, token, code in (
            ("due", due, 1),
            ("edge", edge, 2),
            ("young", young, 3),
            ("other", other, 4),
        )
    }
    queue_row(now - timedelta(hours=49), token=due, format_code=1)
    queue_row(now - timedelta(hours=48), token=edge, format_code=2)  # exactly 48 hours: due
    queue_row(now - timedelta(hours=47, minutes=59), token=young, format_code=3)
    # `other` has a file but no queue row: a live attachment is never touched.
    code, out, err = run_command("purge_removed_attachments")
    assert code == 0 and err == ""
    assert "Purged 2 attachment files, 0 already gone" in out
    assert not paths["due"].exists() and not paths["edge"].exists()
    assert paths["young"].exists() and paths["other"].exists()
    # The row delete was committed: the test's own (other) connection sees it.
    assert list(PurgeQueueEntry.objects.values_list("attachment_uuid", flat=True)) == [young]
    assert AuditLog.objects.count() == 0


def test_a_file_that_is_already_gone_still_removes_its_row(
    clock: Clock, volume: Path, maintenance_accounts: None
) -> None:
    queue_row(clock.current - timedelta(hours=50), format_code=2)
    code, out, err = run_command("purge_removed_attachments")
    assert code == 0 and err == ""
    assert "Purged 0 attachment files, 1 already gone" in out
    assert PurgeQueueEntry.objects.count() == 0


def test_a_failed_row_delete_keeps_the_row_and_the_next_run_finishes_it(
    clock: Clock, volume: Path, maintenance_accounts: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = uuid.uuid4()
    path = write_final(token, 1)
    row = queue_row(clock.current - timedelta(hours=50), token=token)
    with monkeypatch.context() as patch:
        patch.setattr(
            purge, "_DELETE_ROW", "DELETE FROM `tracker_ops`.`no_such_table` WHERE id = %s"
        )
        code, out, err = run_command("purge_removed_attachments")
    assert code == 1
    assert f"queue row {row.pk} could not be purged" in err and str(token) not in out + err
    assert "1 errors" in out
    assert PurgeQueueEntry.objects.filter(pk=row.pk).exists()  # rolled back: the row stays
    assert not path.exists()  # the file went before the failure

    code, out, err = run_command("purge_removed_attachments")  # the file is gone: that is success
    assert code == 0 and "Purged 0 attachment files, 1 already gone" in out
    assert PurgeQueueEntry.objects.count() == 0


def test_a_bad_row_is_reported_and_kept_and_the_other_rows_are_still_purged(
    clock: Clock, volume: Path, tmp_path: Path, maintenance_accounts: None
) -> None:
    old = clock.current - timedelta(hours=50)
    not_v4 = uuid.uuid1()
    outside_target = tmp_path / "outside.png"
    outside_target.write_bytes(b"precious")
    linked = uuid.uuid4()
    link_path = files.final_path(linked, 1)
    link_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        link_path.symlink_to(outside_target)
    except OSError:
        pytest.skip("this system cannot create symbolic links")
    good = uuid.uuid4()
    good_path = write_final(good, 1)
    bad_rows = [queue_row(old, token=not_v4), queue_row(old, token=linked)]
    queue_row(old, token=good)

    code, out, err = run_command("purge_removed_attachments")
    assert code == 1 and "2 bad rows" in out
    for row in bad_rows:
        assert f"queue row {row.pk} does not follow the path rules" in err
    assert str(not_v4) not in out + err and str(linked) not in out + err
    assert not good_path.exists()
    assert outside_target.read_bytes() == b"precious" and link_path.is_symlink()
    assert sorted(PurgeQueueEntry.objects.values_list("pk", flat=True)) == sorted(
        row.pk for row in bad_rows
    )


def test_an_unmounted_attachment_root_stops_the_job_and_deletes_no_row(
    clock: Clock, settings: Any, tmp_path: Path, maintenance_accounts: None
) -> None:
    settings.TRACKER_ATTACHMENT_ROOT = str(tmp_path / "not-mounted")
    queue_row(clock.current - timedelta(hours=50))
    code, _, err = run_command("purge_removed_attachments")
    assert code == 1 and "could not be read" in err
    assert PurgeQueueEntry.objects.count() == 1


def test_a_second_purge_run_while_one_is_working_does_nothing(
    clock: Clock, volume: Path, maintenance_accounts: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = uuid.uuid4()
    path = write_final(token, 1)
    queue_row(clock.current - timedelta(hours=50), token=token)
    entered, release = (threading.Event(), threading.Event())
    real = purge.process_row
    calls: list[int] = []

    def held(*args: Any, **kwargs: Any) -> str:
        calls.append(1)
        entered.set()
        assert release.wait(30)
        return real(*args, **kwargs)

    monkeypatch.setattr(purge, "process_row", held)
    first = Background(lambda: run_command("purge_removed_attachments"))
    first.wait_for(entered)  # the first run holds the lock and is about to take the row
    code, out, err = run_command("purge_removed_attachments")
    assert code == 0 and err == ""
    assert "Another run of purge_removed_attachments is working; nothing was done." in out
    assert path.exists() and PurgeQueueEntry.objects.count() == 1  # the second run did nothing
    assert calls == [1]  # and never reached the row
    release.set()
    code, out, err = first.result()
    assert code == 0 and "Purged 1 attachment files, 0 already gone" in out
    assert not path.exists() and PurgeQueueEntry.objects.count() == 0
    # The lock was released: a later run works and finds nothing to do.
    code, out, _ = run_command("purge_removed_attachments")
    assert code == 0 and "Purged 0 attachment files, 0 already gone" in out
