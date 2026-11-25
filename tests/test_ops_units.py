"""INC-13 tests without a database: the gate rule, the schedule, the replay rules, the 26-hour rule.

They map to no TC (the cases of ``test_restore_gate.py`` need MariaDB), but they prove locally the
rules the database tests rely on: the fail-closed decision, the marker that selects the 503 text, a
header that changes nothing, when the detector runs, what may be replayed, and the migration SQL.
Every value is generated.
"""

from __future__ import annotations

import importlib
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from django.db import OperationalError
from django.db.migrations import RunSQL
from django.db.migrations.operations.special import SeparateDatabaseAndState
from django.test import RequestFactory

from opsmgmt import backup_status, checks, replay, restore_detector, restore_state
from opsmgmt.banner import backup_notice, timed
from opsmgmt.models import OpsState
from tracker import settings_base
from tracker.errors import MESSAGES, RESTORE_GATE_ATTRIBUTE
from tracker.messages import TEXT
from tracker.restore_gate import RestoreGateMiddleware

SEED = {"restore_state": "clear", "restore_reason": "none", "ledger_review": "reviewed"}


# --- the fail-closed rule -----------------------------------------------------------------------


def test_the_seeded_rows_open_the_gate() -> None:
    assert restore_state.decide(SEED) == restore_state.Gate(False, "none")


@pytest.mark.parametrize("missing", ["restore_state", "restore_reason", "ledger_review"])
def test_a_missing_gate_row_closes_the_gate_with_the_reason_unknown(missing: str) -> None:
    rows = {name: value for name, value in SEED.items() if name != missing}
    assert restore_state.decide(rows) == restore_state.Gate(True, "unknown")


def test_an_empty_table_and_unknown_values_close_the_gate() -> None:
    assert restore_state.decide({}) == restore_state.Gate(True, "unknown")
    assert restore_state.decide({**SEED, "restore_state": "open"}).closed
    assert restore_state.decide({**SEED, "restore_reason": "ledger"}).closed
    assert restore_state.decide({**SEED, "ledger_review": "maybe"}).closed
    assert restore_state.decide({**SEED, "restore_state": "clear\n"}).closed


def test_a_pending_state_names_its_reason_and_an_unreviewed_ledger_names_itself() -> None:
    manual = {**SEED, "restore_state": "pending", "restore_reason": "manual"}
    assert restore_state.decide(manual) == restore_state.Gate(True, "manual")
    detected = {**SEED, "restore_state": "pending", "restore_reason": "detected"}
    assert restore_state.decide(detected) == restore_state.Gate(True, "detected")
    unreviewed = {**SEED, "ledger_review": "unreviewed"}
    assert restore_state.decide(unreviewed) == restore_state.Gate(True, "ledger_review")


def test_the_baseline_row_is_not_a_gate_input() -> None:
    assert restore_state.decide({**SEED, "max_updated_seen": "x"}).closed is False


def test_only_a_manual_or_detected_reason_can_close_the_gate() -> None:
    with pytest.raises(ValueError, match="pending only"):
        restore_state.set_pending("ledger")


# --- the model and the migration ---------------------------------------------------------------


def test_the_model_does_not_use_auto_now_and_the_database_moves_updated_at() -> None:
    field = OpsState._meta.get_field("updated_at")
    assert not getattr(field, "auto_now", False) and not getattr(field, "auto_now_add", False)
    assert field.editable is False


def _run_sql_operations(module: str) -> list[RunSQL]:
    migration = importlib.import_module(module).Migration
    found: list[RunSQL] = []
    for operation in migration.operations:
        inner = (
            operation.database_operations
            if isinstance(operation, SeparateDatabaseAndState)
            else [operation]
        )
        found.extend(op for op in inner if isinstance(op, RunSQL))
    return found


def _statements(value: Any) -> list[str]:
    return [value] if isinstance(value, str) else [str(item) for item in value]


@pytest.mark.parametrize(
    "module", ["accounts.migrations.0004_updated_at_on_update", "opsmgmt.migrations.0001_initial"]
)
def test_each_table_gets_its_on_update_from_a_run_sql_with_reverse_sql(module: str) -> None:
    operations = [
        op
        for op in _run_sql_operations(module)
        if any("ON UPDATE" in sql for sql in _statements(op.sql))
    ]
    assert len(operations) == 1
    forward = " ".join(_statements(operations[0].sql))
    backward = " ".join(_statements(operations[0].reverse_sql))
    assert "ON UPDATE CURRENT_TIMESTAMP(6)" in forward
    assert "ON UPDATE" not in backward and "DEFAULT CURRENT_TIMESTAMP(6)" in backward


def test_the_ops_state_create_table_has_no_on_update_and_accounts_0001_is_unchanged() -> None:
    def creates(module: str) -> list[str]:
        return [
            sql
            for op in _run_sql_operations(module)
            for sql in _statements(op.sql)
            if sql.lstrip().startswith("CREATE TABLE")
        ]

    assert all("ON UPDATE" not in sql for sql in creates("opsmgmt.migrations.0001_initial"))
    # accounts.0001 shipped with ON UPDATE inside CREATE TABLE; 0004 adds the reversible RunSQL.
    assert all("ON UPDATE" in sql for sql in creates("accounts.migrations.0001_initial"))


def test_the_check_constraint_allows_only_the_values_of_the_data_design() -> None:
    sql = " ".join(
        statement
        for op in _run_sql_operations("opsmgmt.migrations.0001_initial")
        for statement in _statements(op.sql)
    )
    assert "ck_state_name" in sql and "ck_state_value" in sql
    assert "'none', 'manual', 'detected'" in sql and "ledger" not in sql.replace(
        "ledger_review", ""
    )
    assert "NOT REGEXP '[^0-9 :.-]'" in sql and "CHAR_LENGTH(`value`) = 26" in sql


def test_the_seed_is_the_three_gate_rows_and_no_baseline() -> None:
    migration = importlib.import_module("opsmgmt.migrations.0001_initial")
    assert dict(migration.SEED) == SEED


# --- the settings -------------------------------------------------------------------------------


def test_the_gate_is_right_after_whitenoise_and_in_front_of_everything_else() -> None:
    order = settings_base.MIDDLEWARE
    gate = order.index("tracker.restore_gate.RestoreGateMiddleware")
    assert order[gate - 1] == "whitenoise.middleware.WhiteNoiseMiddleware"  # CD-14
    assert gate < order.index("django.contrib.sessions.middleware.SessionMiddleware")
    assert gate < order.index("policy.middleware.DenyByDefaultMiddleware")


def test_the_production_settings_run_the_restore_checks_and_the_test_settings_do_not() -> None:
    from tracker import settings_test

    assert settings_base.TRACKER_RESTORE_CHECKS is True
    assert settings_test.TRACKER_RESTORE_CHECKS is False
    assert settings_base.TRACKER_BACKUP_STATUS_PATH == "/backup_status/backup.json"


# --- the middleware (no database: the state reads are replaced) ---------------------------------


@pytest.fixture
def gate_on(settings: Any) -> None:
    settings.TRACKER_RESTORE_CHECKS = False


def _get(middleware: RestoreGateMiddleware, **extra: str) -> Any:
    return middleware(RequestFactory().get("/items/", **extra))


def _open(request: Any) -> Any:
    from django.http import HttpResponse

    return HttpResponse("page")


def test_a_closed_gate_is_503_with_the_restore_text_and_logs_the_reason(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, gate_on: None
) -> None:
    monkeypatch.setattr(restore_state, "gate", lambda: restore_state.Gate(True, "manual"))
    middleware = RestoreGateMiddleware(_open)
    with caplog.at_level("WARNING", logger="tracker.restore_gate"):
        response = _get(middleware)
    assert response.status_code == 503
    assert MESSAGES["msg.err_503_restore"] in response.content.decode()
    lines = [r.getMessage() for r in caplog.records if r.name == "tracker.restore_gate"]
    assert lines == ["restore gate closed, reason=manual"]


def test_a_closed_gate_answers_htmx_with_the_fragment_and_the_header(
    monkeypatch: pytest.MonkeyPatch, gate_on: None
) -> None:
    monkeypatch.setattr(restore_state, "gate", lambda: restore_state.Gate(True, "detected"))
    response = _get(RestoreGateMiddleware(_open), HTTP_HX_REQUEST="true")
    body = response.content.decode()
    assert response.status_code == 503 and response["X-Error-Fragment"] == "1"
    assert MESSAGES["msg.err_503_restore"] in body and "<html" not in body


def test_an_open_gate_passes_the_request_on(monkeypatch: pytest.MonkeyPatch, gate_on: None) -> None:
    monkeypatch.setattr(restore_state, "gate", lambda: restore_state.Gate(False, "none"))
    response = _get(RestoreGateMiddleware(_open))
    assert response.status_code == 200 and response.content == b"page"


def test_an_unreadable_state_is_503_with_the_generic_text_and_a_spoofed_header_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, gate_on: None
) -> None:
    def broken() -> restore_state.Gate:
        raise OperationalError(2003, "can't connect")

    monkeypatch.setattr(restore_state, "gate", broken)
    request = RequestFactory().get("/items/", HTTP_X_RESTORE_GATE="1")
    response = RestoreGateMiddleware(_open)(request)
    body = response.content.decode()
    assert response.status_code == 503
    assert MESSAGES["msg.err_503"] in body and MESSAGES["msg.err_503_restore"] not in body
    assert not hasattr(request, RESTORE_GATE_ATTRIBUTE)


def test_the_restore_text_follows_the_marker_the_gate_sets_and_nothing_in_the_request(
    monkeypatch: pytest.MonkeyPatch, gate_on: None
) -> None:
    monkeypatch.setattr(restore_state, "gate", lambda: restore_state.Gate(True, "manual"))
    request = RequestFactory().get("/", HTTP_X_RESTORE_GATE="0")
    RestoreGateMiddleware(_open)(request)
    assert getattr(request, RESTORE_GATE_ATTRIBUTE) is True


# --- when the detector and the reconciliation run ----------------------------------------------


def test_the_schedule_hands_out_start_once_then_periodic_every_five_minutes() -> None:
    now = [1000.0]
    schedule = checks.Schedule(clock=lambda: now[0])
    assert schedule.claim() == checks.START
    assert schedule.claim() is None
    now[0] += 299.9
    assert schedule.claim() is None
    now[0] += 0.1
    assert schedule.claim() == checks.PERIODIC
    assert schedule.claim() is None
    now[0] += 300
    assert schedule.claim() == checks.PERIODIC


@pytest.mark.tc("TC-169")
def test_the_gate_reconciles_and_detects_at_start_and_detects_every_five_minutes(
    monkeypatch: pytest.MonkeyPatch, settings: Any
) -> None:
    settings.TRACKER_RESTORE_CHECKS = True
    calls: list[str] = []
    monkeypatch.setattr("tracker.restore_gate.ledger.reconcile_on_start", lambda: calls.append("l"))
    monkeypatch.setattr(restore_detector, "check", lambda: calls.append("d") or "current")
    monkeypatch.setattr(restore_state, "gate", lambda: restore_state.Gate(False, "none"))
    now = [0.0]
    middleware = RestoreGateMiddleware(_open)
    middleware.schedule = checks.Schedule(clock=lambda: now[0])
    _get(middleware)
    _get(middleware)
    assert calls == ["l", "d"]
    now[0] = 301.0
    _get(middleware)
    assert calls == ["l", "d", "d"]


def test_a_failing_check_and_a_closed_gate_answer_503(
    monkeypatch: pytest.MonkeyPatch, settings: Any
) -> None:
    settings.TRACKER_RESTORE_CHECKS = True

    def broken() -> str:
        raise RuntimeError("bug")

    monkeypatch.setattr("tracker.restore_gate.ledger.reconcile_on_start", lambda: None)
    monkeypatch.setattr(restore_detector, "check", broken)
    monkeypatch.setattr(restore_state, "gate", lambda: restore_state.Gate(True, "manual"))
    assert _get(RestoreGateMiddleware(_open)).status_code == 503


def _failing_gate_setup(
    monkeypatch: pytest.MonkeyPatch, settings: Any, *, fail: str
) -> tuple[RestoreGateMiddleware, list[bool]]:
    """The gate rows say open; the named check raises a non-database error while ``broken``."""
    settings.TRACKER_RESTORE_CHECKS = True
    broken = [True]

    def reconcile() -> None:
        if fail == "ledger" and broken[0]:
            raise RuntimeError("secret-looking-detail")

    def detect() -> str:
        if fail == "detector" and broken[0]:
            raise ValueError("secret-looking-detail")
        return "current"

    monkeypatch.setattr("tracker.restore_gate.ledger.reconcile_on_start", reconcile)
    monkeypatch.setattr(restore_detector, "check", detect)
    monkeypatch.setattr(restore_state, "gate", lambda: restore_state.Gate(False, "none"))
    return RestoreGateMiddleware(_open), broken


@pytest.mark.parametrize("fail", ["detector", "ledger"])
def test_a_check_that_raises_a_non_database_error_closes_the_gate_with_one_error_line(
    monkeypatch: pytest.MonkeyPatch, settings: Any, caplog: pytest.LogCaptureFixture, fail: str
) -> None:
    """CR-001, CD-19: fail closed. 503, the generic text, one ERROR line; the gate rows say open."""
    middleware, _ = _failing_gate_setup(monkeypatch, settings, fail=fail)
    with caplog.at_level("DEBUG", logger="tracker.restore_gate"):
        response = _get(middleware)
    body = response.content.decode()
    assert response.status_code == 503
    assert MESSAGES["msg.err_503"] in body
    assert MESSAGES["msg.err_503_restore"] not in body
    assert "secret-looking-detail" not in body
    records = [r for r in caplog.records if r.name == "tracker.restore_gate"]
    assert [r.levelname for r in records] == ["ERROR"]


def test_the_gate_stays_closed_while_the_check_fails_and_opens_when_it_passes(
    monkeypatch: pytest.MonkeyPatch, settings: Any
) -> None:
    middleware, broken = _failing_gate_setup(monkeypatch, settings, fail="detector")
    assert _get(middleware).status_code == 503
    assert _get(middleware).status_code == 503  # not due again by the clock, still closed
    broken[0] = False
    assert _get(middleware).status_code == 200


# --- the detector's text -----------------------------------------------------------------------


def test_the_baseline_text_is_26_utc_characters_and_reads_back() -> None:
    moment = datetime(2026, 11, 24, 9, 5, 3, 120000, tzinfo=UTC)
    text = restore_detector.format_seen(moment)
    assert text == "2026-11-24 09:05:03.120000" and len(text) == 26
    assert restore_detector.parse_seen(text) == moment
    assert restore_detector.format_seen(moment.astimezone(timezone_plus_two())) == text
    with pytest.raises(ValueError, match="unconverted data"):
        restore_detector.parse_seen(text[:25] + "\n")


def timezone_plus_two() -> Any:
    from datetime import timezone

    return timezone(timedelta(hours=2))


# --- the backup status and its texts -----------------------------------------------------------

NOW = datetime(2026, 11, 24, 12, 0, 0, tzinfo=UTC)


def _data(result: str, age: timedelta | None) -> dict[str, Any]:
    last = None if age is None else (NOW - age).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"result": result, "last_success": last}


def test_the_26_hour_rule_is_strict_and_a_failed_run_always_warns() -> None:
    hours = timedelta(hours=1)
    assert (
        backup_status.evaluate(_data("success", hours * 26 - timedelta(minutes=1)), NOW).state
        == "ok"
    )
    assert backup_status.evaluate(_data("success", hours * 26), NOW).state == "ok"
    assert (
        backup_status.evaluate(_data("success", hours * 26 + timedelta(minutes=1)), NOW).state
        == "warning"
    )
    failed = backup_status.evaluate(_data("failure", hours), NOW)
    assert failed.state == "warning" and failed.last_success == NOW - hours


@pytest.mark.parametrize(
    "data",
    [
        None,
        {},
        {"result": "success"},
        {"result": "failure", "last_success": None},
        {"result": "success", "last_success": "yesterday"},
        {"result": "success", "last_success": "2026-11-24T10:00:00"},
    ],
)
def test_no_readable_success_is_the_none_warning(data: dict[str, Any] | None) -> None:
    status = backup_status.evaluate(data, NOW)
    assert status == backup_status.BackupStatus("none", None)
    assert backup_notice(status) == {"text": TEXT["msg.backup_none"], "timed": None}


def test_a_warning_splits_the_fixed_text_around_one_time_element() -> None:
    status = backup_status.evaluate(_data("failure", timedelta(hours=3)), NOW)
    notice = backup_notice(status)
    assert notice is not None and notice["text"] is None
    parts = notice["timed"]
    assert parts["before"] == "Warning: the last successful backup was on "
    assert parts["between"] == " (UTC " and parts["after"] == ")."
    assert parts["utc"] == "2026-11-24 09:00:00" and parts["iso"] == "2026-11-24T09:00:00Z"
    assert backup_notice(backup_status.evaluate(_data("success", timedelta(hours=1)), NOW)) is None
    assert timed("msg.restore_last", NOW)["before"] == "Last restore: "


# --- what post_restore may replay --------------------------------------------------------------

ENABLED = replay.Account("Reporter", True, False)
ADMIN_ENABLED = replay.Account("Admin", True, False)
DISABLED = replay.Account("Triager", False, False)
ANONYMISED = replay.Account("Reporter", False, True)


def _event(
    number: int, action: str, target: int, outcome: str = "success", detail: str | None = None
) -> tuple[Any, ...]:
    return (number, action, outcome, "user", target, detail)


def test_only_events_that_take_rights_away_are_replayable() -> None:
    accounts = {1: ENABLED, 2: ENABLED, 3: ENABLED, 4: ENABLED, 5: ENABLED}
    events = [
        _event(1, "user_disable", 1),
        _event(2, "mfa_reset", 2),
        _event(3, "mfa_reset_operator", 2),
        _event(4, "password_reset", 3),
        _event(5, "recovery_code_used", 4),
        _event(6, "user_enable", 5),
        _event(7, "role_change", 5),
        _event(8, "anonymise", 5),
    ]
    items = replay.plan(events, [], accounts)
    by_kind = {(item.kind, item.user_id): item for item in items}
    assert by_kind[("disable", 1)].replayable
    assert by_kind[("mfa_reset", 2)].replayable and by_kind[("mfa_reset", 2)].source == "audit 2, 3"
    assert by_kind[("password_reset", 3)].replayable
    assert by_kind[("recovery_code_used", 4)].replayable
    for key in (("enable", 5), ("role_change", 5), ("anonymise", 5)):
        assert not by_kind[key].replayable
    assert "never replayed" in by_kind[("enable", 5)].note
    assert "holds no role" in by_kind[("role_change", 5)].note


def test_a_promotion_or_a_re_enable_is_never_in_the_replayable_items() -> None:
    accounts = {1: DISABLED, 2: ADMIN_ENABLED}
    events = [_event(1, "user_enable", 1), _event(2, "role_change", 2)]
    assert [item for item in replay.plan(events, [], accounts) if item.replayable] == []


def test_refused_events_other_targets_and_missing_accounts_are_not_replayed() -> None:
    accounts = {1: ENABLED, 2: DISABLED, 3: ANONYMISED}
    events = [
        _event(1, "user_disable", 1, outcome="refused"),
        (2, "user_disable", "success", "item", 1, None),
        (3, "user_disable", "success", None, None, None),
        _event(4, "user_disable", 2),
        _event(5, "mfa_reset", 3),
        _event(6, "user_disable", 99),
    ]
    items = replay.plan(events, [], accounts)
    assert [(item.user_id, item.replayable) for item in items] == [
        (2, False),
        (99, False),
        (3, False),
    ]
    assert "already disabled" in items[0].note and "no such account" in items[1].note
    assert "already anonymised" in items[2].note


def test_a_ledger_line_is_listed_unless_the_account_is_already_anonymised() -> None:
    accounts = {1: ENABLED, 2: ANONYMISED, 3: DISABLED}
    lines = [(1, "2026-11-24T10:00:00Z"), (2, "2026-11-24T10:00:00Z"), (3, "x"), (4, "y")]
    items = replay.plan([], lines, accounts)
    assert [(item.user_id, item.replayable) for item in items] == [
        (1, True),
        (3, True),
        (4, False),
    ]
    assert all(item.kind == "anonymise" for item in items)
    assert items[0].source == "ledger 2026-11-24T10:00:00Z"


def test_items_are_ordered_so_an_account_is_disabled_before_it_is_anonymised() -> None:
    accounts = {1: ENABLED, 2: ENABLED}
    items = replay.plan(
        [_event(1, "mfa_reset", 2), _event(2, "user_disable", 2)],
        [(1, "2026-11-24T10:00:00Z")],
        accounts,
    )
    assert [item.kind for item in items] == ["disable", "mfa_reset", "anonymise"]


# --- CD-12: the role in the audit entry and the replay of role changes ---------------------------

ROLE_CASES = {1: ADMIN_ENABLED, 2: ENABLED, 3: replay.Account("Triager", True, False)}


def test_the_audit_detail_of_role_change_is_exactly_one_role_name() -> None:
    from audit.codes import ROLE_DETAILS
    from audit.writer import OPERATOR, _build_row

    assert ROLE_DETAILS == {
        "Reporter": "role_reporter",
        "Triager": "role_triager",
        "Admin": "role_admin",
    }
    row = _build_row("role_change", OPERATOR, ("user", 4), "success", None, ["role_triager"])
    assert row[-1] == "role_triager"
    for bad in (None, ["title"], ["role_owner"], ["role_admin", "role_triager"], ["Admin"], []):
        with pytest.raises(ValueError, match="role|detail"):
            _build_row("role_change", OPERATOR, ("user", 4), "success", None, bad)
    with pytest.raises(ValueError, match="role_change only"):
        _build_row("item_edit", OPERATOR, ("item", 4), "success", None, ["role_admin"])


def test_a_later_demotion_is_replayable_and_a_promotion_is_listed_and_never_applied() -> None:
    events = [
        _event(1, "role_change", 1, detail="role_reporter"),  # Admin -> Reporter: a demotion
        _event(2, "role_change", 2, detail="role_admin"),  # Reporter -> Admin: a promotion
        _event(3, "role_change", 3, detail="role_triager"),  # no change
    ]
    items = {item.user_id: item for item in replay.plan(events, [], ROLE_CASES)}
    assert items[1].kind == "demote" and items[1].replayable and items[1].role == "Reporter"
    assert items[2].kind == "role_change" and not items[2].replayable
    assert "promotion" in items[2].note and "never applied" in items[2].note
    assert not items[3].replayable and "already Triager" in items[3].note


def test_the_newest_of_several_role_changes_for_one_account_decides() -> None:
    accounts = {1: ADMIN_ENABLED}
    down_then_up = [
        _event(5, "role_change", 1, detail="role_reporter"),
        _event(9, "role_change", 1, detail="role_triager"),
    ]
    (item,) = replay.plan(down_then_up, [], accounts)
    assert item.role == "Triager" and item.source == "audit 5, 9"
    # The order of the list does not matter: the highest entry ID is the newest.
    (item,) = replay.plan(list(reversed(down_then_up)), [], accounts)
    assert item.role == "Triager"
    up_last = [
        _event(5, "role_change", 1, detail="role_reporter"),
        _event(9, "role_change", 1, detail="role_admin"),
    ]
    (item,) = replay.plan(up_last, [], accounts)
    assert not item.replayable and "already Admin" in item.note


def test_a_demotion_is_applied_before_the_other_items_of_the_account() -> None:
    accounts = {1: ADMIN_ENABLED}
    events = [_event(1, "mfa_reset", 1), _event(2, "role_change", 1, detail="role_reporter")]
    assert [item.kind for item in replay.plan(events, [], accounts)] == ["demote", "mfa_reset"]


def test_healthz_still_answers_through_the_real_wsgi_app_with_the_gate_after_whitenoise() -> None:
    from ops_support import wsgi_get

    assert wsgi_get("/healthz") == ("200 OK", b"ok")
