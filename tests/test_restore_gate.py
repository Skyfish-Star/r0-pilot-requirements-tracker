"""INC-13 integration tests: the restore gate, the detector, the two commands, the status screen.

TC-172, TC-271, TC-273 and TC-295 to TC-304 (SEC-085, SEC-093, REQ-070, MOD-001, MOD-010,
MOD-011, API-032, API-035, API-036, DAT-012). They need MariaDB, so they run in CI (CD-01) and are
deselected locally with ``-m "not db"``. The tests are transactional and ``clean_ops_tables`` puts
the three seeded ``ops_state`` rows back, because an empty table closes the gate for every later
test. Every value is generated. A command is run through ``run_from_argv``, as ``manage.py`` does;
the operator's typed answer is put on ``sys.stdin``.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from django.db import connection

from accounts.models import User
from accounts_support import make_user, new_client, shared_password, signed_in_client
from admin_support import admin_client, make_admin
from attachments import files, imgclient, quota
from attachments.models import PurgeQueueEntry
from attachments_support import png, upload
from audit import OPERATOR, SYSTEM, record
from audit.models import AuditLog
from items_support import make_item
from maintenance import purge
from ops_support import read_rows, set_rows, stamp, wsgi_get
from opsmgmt import backup_status, restore_detector
from privacy import anonymise, ledger
from sessions_app.models import Session
from tracker.errors import MESSAGES
from tracker.messages import TEXT

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
]

RESTORE_TEXT = MESSAGES["msg.err_503_restore"]
GENERIC_TEXT = MESSAGES["msg.err_503"]
Command = Callable[..., tuple[int, str, str]]


def get(path: str, **extra: Any) -> Any:
    return new_client(raise_request_exception=False).get(path, **extra)


def body_of(response: Any) -> str:
    return str(response.content.decode())


def gate_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "tracker.restore_gate"]


def audit_actions(action: str) -> list[AuditLog]:
    return list(AuditLog.objects.filter(action=action).order_by("id"))


def newest_change() -> datetime:
    """The newest ``updated_at`` of the items and the accounts, from SQL and not from the code."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT GREATEST((SELECT MAX(updated_at) FROM item), "
            "(SELECT MAX(updated_at) FROM user_account))"
        )
        row = cursor.fetchone()
    assert row is not None and row[0] is not None
    return row[0]  # type: ignore[no-any-return]


def some_item() -> Any:
    return make_item(make_user("Reporter", prefix="rep"))


# --- TC-271, TC-273: the gate answers 503 and chooses the text from its own marker -------------


@pytest.mark.tc("TC-271", "TC-169")
def test_a_pending_restore_is_503_with_the_fragment_and_healthz_stays_200() -> None:
    set_rows(restore_state="pending", restore_reason="manual")
    response = get("/items/", HTTP_HX_REQUEST="true")
    body = body_of(response)
    assert response.status_code == 503 and response["X-Error-Fragment"] == "1"
    assert RESTORE_TEXT in body and "<html" not in body
    assert wsgi_get("/healthz") == ("200 OK", b"ok")
    # CD-14: static files keep answering while the gate is closed; every other route is 503.
    assert get("/static/css/app.css").status_code == 200
    assert get("/static/css/no-such-file.css").status_code == 503
    for path in ("/login", "/items/", "/manage/status", "/"):
        assert get(path).status_code == 503, path


@pytest.mark.tc("TC-273")
def test_the_503_page_text_follows_the_gate_marker_and_not_a_header(
    settings: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. The gate is closed.
    set_rows(restore_state="pending", restore_reason="detected")
    closed = get("/items/")
    assert closed.status_code == 503 and RESTORE_TEXT in body_of(closed)
    set_rows(restore_state="clear", restore_reason="none")

    # 2. The image worker is busy: the upload's own 503 text, not the restore text.
    root = tmp_path / "attachments"
    (root / "incoming").mkdir(parents=True)
    (tmp_path / "locks").mkdir()
    settings.TRACKER_ATTACHMENT_ROOT = str(root)
    settings.TRACKER_UPLOAD_LOCK_DIR = str(tmp_path / "locks")
    monkeypatch.setattr(quota, "free_bytes", lambda: 50_000_000_000)

    def busy(data: bytes) -> imgclient.Processed:
        raise imgclient.WorkerBusy

    monkeypatch.setattr(imgclient, "process", busy)
    triager = make_user("Triager", prefix="tri")
    client = signed_in_client(triager, raise_request_exception=False)
    worker = upload(client, some_item(), png())
    assert worker.status_code == 503
    assert TEXT["msg.upload_down"] in body_of(worker) and RESTORE_TEXT not in body_of(worker)
    monkeypatch.undo()

    # 3. A database outage, and a request that carries the header X-Restore-Gate: 1.
    from opsmgmt import restore_state

    def outage() -> dict[str, str]:
        from django.db import OperationalError

        raise OperationalError(2006, "server has gone away")

    monkeypatch.setattr(restore_state, "read_rows", outage)
    down = get("/login", HTTP_X_RESTORE_GATE="1")
    assert down.status_code == 503
    assert GENERIC_TEXT in body_of(down) and RESTORE_TEXT not in body_of(down)


# --- TC-295 to TC-297: a missing gate row closes the gate, reason unknown ----------------------


def _assert_closed_as_unknown(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        response = get("/login")
    assert response.status_code == 503 and RESTORE_TEXT in body_of(response)
    assert gate_lines(caplog) == ["restore gate closed, reason=unknown"]


@pytest.mark.tc("TC-295", "TC-169")
def test_no_restore_state_row_closes_the_gate_and_healthz_answers(
    caplog: pytest.LogCaptureFixture,
) -> None:
    set_rows(restore_state=None, restore_reason="none", ledger_review="reviewed")
    _assert_closed_as_unknown(caplog)
    assert wsgi_get("/healthz") == ("200 OK", b"ok")


@pytest.mark.tc("TC-296")
def test_no_restore_reason_row_closes_the_gate(caplog: pytest.LogCaptureFixture) -> None:
    set_rows(restore_state="clear", restore_reason=None, ledger_review="reviewed")
    _assert_closed_as_unknown(caplog)


@pytest.mark.tc("TC-297")
def test_no_ledger_review_row_closes_the_gate(caplog: pytest.LogCaptureFixture) -> None:
    set_rows(restore_state="clear", restore_reason="none", ledger_review=None)
    _assert_closed_as_unknown(caplog)


# --- TC-298 to TC-300: the baseline of the detector --------------------------------------------


@pytest.mark.tc("TC-298")
def test_an_absent_baseline_is_inserted_with_the_newest_change_and_nothing_is_flagged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    some_item()
    make_user("Triager", prefix="tri")
    newest = newest_change()
    assert "max_updated_seen" not in read_rows()
    with caplog.at_level(logging.WARNING):
        result = restore_detector.check()
        response = get("/login")
    rows = read_rows()
    assert result == restore_detector.BASELINE
    assert rows["max_updated_seen"] == stamp(newest) and len(rows["max_updated_seen"]) == 26
    assert rows["restore_state"] == "clear"
    assert audit_actions("restore_detected") == []
    inserts = [
        r for r in caplog.records if r.name == "tracker.restore" and "inserted" in r.getMessage()
    ]
    assert len(inserts) == 1 and inserts[0].levelno == logging.WARNING
    assert response.status_code == 200


@pytest.mark.tc("TC-299")
def test_no_baseline_is_inserted_while_a_restore_is_pending() -> None:
    set_rows(restore_state="pending", restore_reason="manual")
    some_item()
    assert restore_detector.check() == restore_detector.SKIPPED
    rows = read_rows()
    assert "max_updated_seen" not in rows and rows["restore_state"] == "pending"


@pytest.mark.tc("TC-300")
def test_an_empty_database_stores_no_baseline_until_there_is_data() -> None:
    assert restore_detector.check() == restore_detector.EMPTY
    assert "max_updated_seen" not in read_rows() and read_rows()["restore_state"] == "clear"
    assert get("/login").status_code == 200
    some_item()
    assert restore_detector.check() == restore_detector.BASELINE
    assert "max_updated_seen" in read_rows()


# --- TC-303: an older database is detected ------------------------------------------------------


@pytest.mark.tc("TC-303", "TC-169")
def test_an_older_database_closes_the_gate_as_detected_with_one_system_audit_entry() -> None:
    some_item()
    set_rows(max_updated_seen=stamp(datetime.now(UTC) + timedelta(days=1)))
    assert restore_detector.check() == restore_detector.DETECTED
    rows = read_rows()
    assert (rows["restore_state"], rows["restore_reason"]) == ("pending", "detected")
    entries = audit_actions("restore_detected")
    assert len(entries) == 1
    entry = entries[0]
    assert (entry.actor_type, entry.actor_user_id, entry.target_type) == ("system", None, None)
    assert get("/login").status_code == 503
    assert restore_detector.check() == restore_detector.SKIPPED  # no second entry while pending
    assert len(audit_actions("restore_detected")) == 1


def test_a_newer_change_moves_the_baseline_forward_and_never_back() -> None:
    some_item()
    old = datetime.now(UTC) - timedelta(days=1)
    set_rows(max_updated_seen=stamp(old))
    assert restore_detector.check() == restore_detector.CURRENT
    stored = read_rows()["max_updated_seen"]
    assert stored == stamp(newest_change())


# --- TC-302, TC-301, TC-304: the commands --------------------------------------------------------


@pytest.mark.tc("TC-302", "TC-169")
def test_begin_restore_sets_pending_manual_and_writes_the_audit_entry(
    restore_command: Command,
) -> None:
    assert read_rows()["restore_reason"] == "none"
    code, out, _ = restore_command("begin_restore")
    rows = read_rows()
    assert code == 0 and (rows["restore_state"], rows["restore_reason"]) == ("pending", "manual")
    entry = audit_actions("restore_begin")[0]
    assert (entry.actor_type, entry.actor_user_id, entry.target_type) == ("operator", None, None)
    assert "manual" in out and get("/login").status_code == 503


@pytest.mark.tc("TC-301")
def test_post_restore_prints_the_reason_first_then_clears_state_and_reason(
    restore_command: Command, ledger_file: Path
) -> None:
    some_item()
    set_rows(restore_state="pending", restore_reason="manual", ledger_review="reviewed")
    code, out, err = restore_command("post_restore", answer="apply")
    assert code == 0, err
    assert out.splitlines()[0] == "Restore reason: manual"
    rows = read_rows()
    assert (rows["restore_state"], rows["restore_reason"]) == ("clear", "none")
    assert rows["ledger_review"] == "reviewed" and rows["max_updated_seen"] == stamp(
        newest_change()
    )
    assert len(audit_actions("restore_post")) == 1
    assert get("/login").status_code == 200


@pytest.mark.tc("TC-304")
def test_a_ledger_line_for_a_non_anonymised_account_closes_the_gate_until_post_restore(
    restore_command: Command, ledger_file: Path
) -> None:
    account = make_user("Reporter", prefix="led")
    ledger.append(int(account.pk))
    result = ledger.reconcile_on_start()
    rows = read_rows()
    assert result.unreviewed and rows["ledger_review"] == "unreviewed"
    assert rows["restore_reason"] == "none" and rows["restore_state"] == "clear"
    assert get("/login").status_code == 503

    code, out, err = restore_command("post_restore", answer="apply")
    assert code == 0, err
    assert read_rows()["ledger_review"] == "reviewed" and read_rows()["restore_reason"] == "none"
    assert get("/login").status_code == 200
    # The confirmed line was applied, once: the account is anonymised and the ledger has one line.
    account.refresh_from_db()
    assert account.anonymised and not account.is_enabled
    assert len(ledger.read_all()) == 1
    assert "no audit entry" in out
    operator = {e.action for e in AuditLog.objects.filter(actor_type="operator")}
    assert {"user_disable", "anonymise", "restore_post"} <= operator


# --- post_restore and the ledger: extra tests (no TC) -------------------------------------------


def test_skip_replay_applies_nothing_and_leaves_the_flag(
    restore_command: Command, ledger_file: Path
) -> None:
    account = make_user("Reporter", prefix="led")
    ledger.append(int(account.pk))
    ledger.reconcile_on_start()
    set_rows(restore_state="pending", restore_reason="manual")
    code, out, _ = restore_command("post_restore", "--skip-replay")
    assert code == 0 and "nothing was applied" in out
    rows = read_rows()
    assert rows["restore_state"] == "pending" and rows["ledger_review"] == "unreviewed"
    account.refresh_from_db()
    assert account.is_enabled and not account.anonymised
    assert audit_actions("restore_post")[0].outcome == "refused"


def test_answering_skip_applies_nothing_but_ends_the_review(
    restore_command: Command, ledger_file: Path
) -> None:
    account = make_user("Reporter", prefix="led")
    ledger.append(int(account.pk))
    ledger.reconcile_on_start()
    code, _, _ = restore_command("post_restore", answer="skip")
    assert code == 0 and read_rows()["ledger_review"] == "reviewed"
    account.refresh_from_db()
    assert account.is_enabled and not account.anonymised


def test_any_other_answer_cancels_and_changes_nothing_more(
    restore_command: Command, ledger_file: Path
) -> None:
    set_rows(restore_state="pending", restore_reason="manual")
    code, _, err = restore_command("post_restore", answer="yes please")
    assert code == 1 and "Cancelled" in err
    assert read_rows()["restore_state"] == "pending"


def test_post_restore_deletes_sessions_and_clears_the_purge_queue(
    restore_command: Command, ledger_file: Path
) -> None:
    user = make_user("Reporter", prefix="ses")
    signed_in_client(user)
    PurgeQueueEntry.objects.create(attachment_uuid=uuid.uuid4(), format_code=1)
    assert Session.objects.count() == 1 and PurgeQueueEntry.objects.count() == 1
    code, _, _ = restore_command("post_restore", answer="skip")
    assert code == 0 and Session.objects.count() == 0 and PurgeQueueEntry.objects.count() == 0


def test_the_purge_skips_a_queue_row_that_post_restore_has_cleared(
    settings: Any, tmp_path: Path
) -> None:
    settings.TRACKER_ATTACHMENT_ROOT = str(tmp_path)
    token = uuid.uuid4()
    path = files.final_path(token, 1)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"x")
    # The row id was read as due, then post_restore cleared the queue before the row was locked.
    assert purge.process_row(987654, token, 1, "default", tmp_path) == purge.ABSENT
    assert path.exists()


def test_a_replayed_disable_and_mfa_reset_are_applied_only_after_the_confirmation(
    restore_command: Command, ledger_file: Path
) -> None:
    target = make_user("Triager", prefix="tgt", totp=True)
    other = make_admin()
    # Events newer than the restored data: written after both accounts exist.
    record("user_disable", other, ("user", int(target.pk)))
    record("mfa_reset", other, ("user", int(target.pk)))
    record("user_enable", other, ("user", int(target.pk)))
    # A promotion (CD-12): listed, never applied. A role_change without a role can no longer be
    # written; that branch of the replay planner is covered by tests/test_ops_units.py.
    record("role_change", other, ("user", int(target.pk)), detail=["role_admin"])
    set_rows(restore_state="pending", restore_reason="manual")

    code, out, _ = restore_command("post_restore", answer="skip")
    target.refresh_from_db()
    assert code == 0 and target.is_enabled and target.has_totp
    assert "never replayed" in out and "promotion to Admin: listed, never applied" in out

    set_rows(restore_state="pending", restore_reason="manual")
    code, out, _ = restore_command("post_restore", answer="apply")
    target.refresh_from_db()
    assert code == 0 and not target.is_enabled and not target.has_totp
    assert target.role == "Triager"  # the promotion stays unapplied after "apply" too
    assert User.objects.get(pk=other.pk).role == "Admin"


def test_a_replayed_password_reset_refuses_the_restored_password_and_says_who_needs_a_reset(
    restore_command: Command, ledger_file: Path
) -> None:
    """SR-002, CD-20, THR-042: the old password is refused after the replay."""
    target = make_user("Triager", prefix="pwr")
    other = make_admin()
    record("password_reset", other, ("user", int(target.pk)))

    def sign_in() -> Any:
        return new_client().post(
            "/login", {"login_name": target.login_name, "password": shared_password()}
        )

    # With "skip" nothing is applied: the restored password still works.
    set_rows(restore_state="pending", restore_reason="manual")
    listing = f"password_reset account {target.pk} (audit "
    summary = (
        f"Account {target.pk}: the restored password is refused. The account needs an "
        "Admin password reset before it can sign in (CD-20)."
    )
    code, out, _ = restore_command("post_restore", answer="skip")
    assert code == 0 and listing in out and "needs an Admin password reset" in out
    assert summary not in out  # the per-account summary follows an applied replay only
    assert sign_in().status_code == 302

    set_rows(restore_state="pending", restore_reason="manual")
    code, out, _ = restore_command("post_restore", answer="apply")
    assert code == 0
    assert listing in out and "refuse the restored password" in out
    assert "needs an Admin password reset" in out  # the listing names the consequence too
    assert summary in out
    target.refresh_from_db()
    assert target.must_change_password is True and target.temp_password_expires_at is not None
    refused = sign_in()
    assert refused.status_code == 200
    assert TEXT["msg.login_failed"] in refused.content.decode()


def test_the_reconcile_appends_a_missing_ledger_line_and_leaves_the_gate_open(
    ledger_file: Path,
) -> None:
    account = make_user("Reporter", prefix="anon", is_enabled=False)
    anonymise(account, OPERATOR, append_to_ledger=False)  # anonymised, and no ledger line yet
    result = ledger.reconcile_on_start()
    assert result.appended == [int(account.pk)] and not result.unreviewed
    assert [uid for uid, _ in ledger.read_all()] == [int(account.pk)]
    assert read_rows()["ledger_review"] == "reviewed"


def test_a_damaged_ledger_closes_the_gate_for_review(ledger_file: Path) -> None:
    ledger_file.write_text("not json\n", encoding="utf-8")
    assert ledger.reconcile_on_start().unreviewed
    assert read_rows()["ledger_review"] == "unreviewed"


def test_with_the_checks_on_the_first_request_runs_the_detector_and_catches_an_older_database(
    settings: Any, ledger_file: Path
) -> None:
    settings.TRACKER_RESTORE_CHECKS = True
    some_item()
    set_rows(max_updated_seen=stamp(datetime.now(UTC) + timedelta(days=1)))
    assert get("/login").status_code == 503  # detected at start-up, answered in the same request
    assert read_rows()["restore_reason"] == "detected"


# --- TC-172: the Admin status screen and the banner --------------------------------------------


@pytest.mark.tc("TC-172", "TC-226")
def test_the_status_screen_and_the_banner_warn_after_a_failure_or_26_hours_and_only_for_admins(
    clock: Any,
    backup_file: Callable[..., Path],
    caplog: pytest.LogCaptureFixture,
) -> None:
    admin = make_admin()
    client = admin_client(admin)
    now = clock()
    prefix = "Warning: the last successful backup was on "

    def pages(case: str) -> tuple[str, str]:
        with caplog.at_level(logging.WARNING):
            status = client.get("/manage/status")
            other = client.get("/manage/users/")
        assert status.status_code == 200 and other.status_code == 200, case
        return body_of(status), body_of(other)

    # A failed run: the warning names the last success, and the failure is in the log.
    success = now - timedelta(hours=1)
    backup_file("failure", success)
    caplog.clear()
    for page in pages("failure"):
        assert prefix in page and success.strftime("%Y-%m-%d %H:%M:%S") in page
    assert any(
        r.name == "tracker.backup" and "did not succeed" in r.getMessage() for r in caplog.records
    )

    # 26 h 01 min old: warning. 25 h 59 min old: none.
    old = now - timedelta(hours=26, minutes=1)
    backup_file("success", old)
    for page in pages("26h01"):
        assert prefix in page and old.strftime("%Y-%m-%d %H:%M:%S") in page
    backup_file("success", now - timedelta(hours=25, minutes=59))
    for page in pages("25h59"):
        assert prefix not in page and TEXT["msg.backup_none"] not in page

    # No success ever: msg.backup_none.
    backup_file("failure", None)
    for page in pages("never"):
        assert TEXT["msg.backup_none"] in page and prefix not in page

    # A Reporter and a Triager are refused.
    for role in ("Reporter", "Triager"):
        refused = signed_in_client(make_user(role), raise_request_exception=False)
        assert refused.get("/manage/status").status_code == 403


def test_the_status_screen_shows_the_last_restore_and_detection_or_none_recorded() -> None:
    admin = make_admin()
    client = admin_client(admin)
    page = body_of(client.get("/manage/status"))
    assert TEXT["msg.restore_last_none"] in page and TEXT["msg.detect_last_none"] in page
    record("restore_post", OPERATOR)
    record("restore_detected", SYSTEM)
    record("restore_post", OPERATOR, outcome="refused")
    page = body_of(client.get("/manage/status"))
    assert "Last restore: " in page and "Last automatic detection: " in page
    assert "none recorded" not in page
    assert backup_status.status_path()  # the setting exists


def test_the_status_screen_is_get_only_and_needs_a_login() -> None:
    assert get("/manage/status").status_code == 302
    client = admin_client(make_admin())
    assert client.post("/manage/status").status_code in (403, 405)


# --- CD-12: post_restore replays role demotions and only lists promotions ------------------------


def _roles(*users: User) -> list[str]:
    return [User.objects.get(pk=user.pk).role for user in users]


def test_post_restore_reapplies_a_demotion_and_lists_a_promotion_without_applying_it(
    restore_command: Command, ledger_file: Path
) -> None:
    demoted = make_user("Admin", prefix="dem", totp=True)
    promoted = make_user("Reporter", prefix="pro")
    actor = make_admin()
    record("role_change", actor, ("user", int(demoted.pk)), detail=["role_reporter"])
    record("role_change", actor, ("user", int(promoted.pk)), detail=["role_admin"])
    set_rows(restore_state="pending", restore_reason="manual")

    code, out, err = restore_command("post_restore", answer="apply")
    assert code == 0, err
    assert _roles(demoted, promoted) == ["Reporter", "Reporter"]
    assert "promotion to Admin: listed, never applied" in out
    entries = AuditLog.objects.filter(action="role_change", actor_type="operator")
    assert [(e.target_id, e.detail) for e in entries] == [(demoted.pk, "role_reporter")]


def test_a_demotion_is_not_applied_before_the_confirmation_or_when_the_answer_is_skip(
    restore_command: Command, ledger_file: Path
) -> None:
    demoted = make_user("Admin", prefix="dem", totp=True)
    record("role_change", make_admin(), ("user", int(demoted.pk)), detail=["role_triager"])
    set_rows(restore_state="pending", restore_reason="manual")
    assert restore_command("post_restore", "--skip-replay")[0] == 0
    assert _roles(demoted) == ["Admin"]
    assert restore_command("post_restore", answer="skip")[0] == 0
    assert _roles(demoted) == ["Admin"]


def test_the_newest_of_several_role_changes_for_one_account_wins(
    restore_command: Command, ledger_file: Path
) -> None:
    account = make_user("Admin", prefix="two", totp=True)
    actor = make_admin()
    record("role_change", actor, ("user", int(account.pk)), detail=["role_reporter"])
    record("role_change", actor, ("user", int(account.pk)), detail=["role_triager"])
    set_rows(restore_state="pending", restore_reason="manual")
    assert restore_command("post_restore", answer="apply")[0] == 0
    assert _roles(account) == ["Triager"]


def test_a_role_change_without_a_role_or_with_a_wrong_value_is_refused_at_write_time() -> None:
    actor = make_admin()
    account = make_user("Reporter", prefix="bad")
    for detail in (None, ["title"], ["role_owner"]):
        with pytest.raises(ValueError, match="role|detail"):
            record("role_change", actor, ("user", int(account.pk)), detail=detail)
    assert AuditLog.objects.filter(action="role_change").count() == 0
