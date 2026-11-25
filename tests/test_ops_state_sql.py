"""INC-13 integration tests of the ``ops_state`` table and the ``ON UPDATE`` of ``updated_at``.

TC-294, TC-305, TC-323, TC-343 and TC-344 (SEC-085, SEC-093, DAT-012, DAT-013, DAT-001). They need
MariaDB, so they run in CI (CD-01). In CI the connection is the throw-away root account of the
service container, not ``app`` (build report, INC-01 deviation 8); the constraints are the same.
The raw SQL of TC-294 and TC-323 runs inside a transaction that is rolled back. TC-343 waits 1.1 s
of real time on purpose: the database clock is not frozen. TC-344 changes the structure of two
tables and puts it back in a ``finally``; TC-305 migrates ``opsmgmt`` to zero and forward again.
Every value is generated.
"""

from __future__ import annotations

import importlib
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from django.core.management import call_command
from django.db import DatabaseError, connection, transaction
from django.db.migrations import RunSQL
from django.db.migrations.operations.special import SeparateDatabaseAndState
from django.db.models import F, Value
from django.db.models.functions import Replace

from accounts.models import User
from accounts_support import make_user, new_client
from ops_support import SEED, read_rows, set_rows, stamp

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
]

UPDATE_VALUE = "UPDATE `tracker_ops`.`ops_state` SET value = %s WHERE name = %s"
INSERT_ROW = "INSERT INTO `tracker_ops`.`ops_state` (name, value) VALUES (%s, %s)"


def run(sql: str, params: list[object]) -> None:
    with connection.cursor() as cursor:
        cursor.execute(sql, params)


def refused(sql: str, params: list[object]) -> None:
    """The statement fails with error 4025 naming ``ck_state_value``; nothing is written."""
    with pytest.raises(DatabaseError) as error, transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(sql, params)
    assert "4025" in str(error.value)
    assert "ck_state_value" in str(error.value)


def value_of(name: str) -> str | None:
    return read_rows().get(name)


@pytest.mark.tc("TC-294")
def test_only_the_listed_values_are_accepted_and_a_trailing_newline_is_refused() -> None:
    with transaction.atomic():
        run(UPDATE_VALUE, ["pending", "restore_state"])
        assert value_of("restore_state") == "pending"
        refused(UPDATE_VALUE, ["open", "restore_state"])
        assert value_of("restore_state") == "pending"
        refused(UPDATE_VALUE, ["clear\n", "restore_state"])
        assert value_of("restore_state") == "pending"

        valid = stamp(datetime(2026, 11, 24, 9, 5, 3, 120000, tzinfo=UTC))
        assert len(valid) == 26
        run(INSERT_ROW, ["max_updated_seen", valid])
        assert value_of("max_updated_seen") == valid
        run("DELETE FROM `tracker_ops`.`ops_state` WHERE name = %s", ["max_updated_seen"])
        refused(INSERT_ROW, ["max_updated_seen", valid[:25] + "\n"])
        assert value_of("max_updated_seen") is None
        transaction.set_rollback(True)


@pytest.mark.tc("TC-323")
def test_the_reason_ledger_is_refused_and_the_three_real_reasons_are_accepted() -> None:
    set_rows(restore_reason="manual")
    with transaction.atomic():
        refused(UPDATE_VALUE, ["ledger", "restore_reason"])
        assert value_of("restore_reason") == "manual"
        for reason in ("none", "manual", "detected"):
            run(UPDATE_VALUE, [reason, "restore_reason"])
            assert value_of("restore_reason") == reason
        transaction.set_rollback(True)


# --- TC-343: the database moves updated_at, whatever way the row is changed --------------------


def _updated_at(sql: str, params: list[object]) -> datetime:
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        row = cursor.fetchone()
    assert row is not None
    return row[0]  # type: ignore[no-any-return]


@pytest.mark.tc("TC-343")
def test_each_update_moves_updated_at_forward_and_neither_field_uses_auto_now() -> None:
    from opsmgmt.models import OpsState

    account = make_user("Reporter", prefix="upd")
    read_user = ("SELECT updated_at FROM `user_account` WHERE id = %s", [int(account.pk)])
    read_ops = (
        "SELECT updated_at FROM `tracker_ops`.`ops_state` WHERE name = %s",
        ["restore_reason"],
    )

    def moves(read: tuple[str, list[object]], change: Callable[[], object]) -> None:
        before = _updated_at(*read)
        time.sleep(1.1)
        change()
        assert _updated_at(*read) > before

    users = User.objects.filter(pk=account.pk)
    ops = OpsState.objects.filter(name="restore_reason")
    moves(read_user, lambda: users.update(display_name="Changed by update"))
    moves(read_user, lambda: users.update(failed_login_count=F("failed_login_count") + 1))
    moves(read_ops, lambda: ops.update(value="manual"))
    moves(
        read_ops, lambda: ops.update(value=Replace(F("value"), Value("manual"), Value("detected")))
    )

    for model in (User, OpsState):
        field = model._meta.get_field("updated_at")
        assert not getattr(field, "auto_now", False)
        assert not getattr(field, "auto_now_add", False)


# --- TC-344: the RunSQL of each migration, backwards and forwards ------------------------------


def _on_update_operation(module: str) -> RunSQL:
    migration = importlib.import_module(module).Migration
    found: list[RunSQL] = []
    for operation in migration.operations:
        inner = (
            operation.database_operations
            if isinstance(operation, SeparateDatabaseAndState)
            else [operation]
        )
        found.extend(
            op
            for op in inner
            if isinstance(op, RunSQL) and "ON UPDATE" in " ".join(_statements(op.sql))
        )
    assert len(found) == 1
    return found[0]


def _statements(value: Any) -> list[str]:
    return [value] if isinstance(value, str) else [str(item) for item in value]


SHOW_CREATE = {
    "`user_account`": "SHOW CREATE TABLE `user_account`",
    "`tracker_ops`.`ops_state`": "SHOW CREATE TABLE `tracker_ops`.`ops_state`",
}


def _create_table(table: str) -> str:
    with connection.cursor() as cursor:
        cursor.execute(SHOW_CREATE[table])
        row = cursor.fetchone()
    assert row is not None
    return str(row[1]).lower()


def _execute(statements: list[str]) -> None:
    with connection.cursor() as cursor:
        for statement in statements:
            cursor.execute(statement)


@pytest.mark.tc("TC-344")
def test_the_on_update_runsql_of_both_tables_reverses_and_applies_again() -> None:
    steps = [
        ("`user_account`", _on_update_operation("accounts.migrations.0004_updated_at_on_update")),
        ("`tracker_ops`.`ops_state`", _on_update_operation("opsmgmt.migrations.0001_initial")),
    ]
    marker = "on update current_timestamp(6)"
    for table, _ in steps:
        assert marker in _create_table(table)
    try:
        for table, operation in steps:
            _execute(_statements(operation.reverse_sql))
            shown = _create_table(table)
            assert marker not in shown and "default current_timestamp(6)" in shown
    finally:
        for _, operation in steps:
            _execute(_statements(operation.sql))
    for table, _ in steps:
        assert marker in _create_table(table)


# --- TC-305: a fresh migration seeds the three gate rows ---------------------------------------


@pytest.mark.tc("TC-305")
def test_the_migration_seeds_exactly_the_three_gate_rows_and_the_gate_is_open() -> None:
    try:
        call_command("migrate", "opsmgmt", "zero", verbosity=0, interactive=False)
        call_command("migrate", "opsmgmt", verbosity=0, interactive=False)
        assert read_rows() == dict(SEED)
        assert "max_updated_seen" not in read_rows()
        assert new_client().get("/login", secure=True).status_code == 200
    finally:
        call_command("migrate", "opsmgmt", verbosity=0, interactive=False)
