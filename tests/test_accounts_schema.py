"""TC-291 and extra schema checks of ``user_account``, ``login_failure``, ``login_throttle``.

Raw SQL inside the test's rolled-back transaction, every other column valid. They need MariaDB,
so they run in CI (CD-01) and are deselected locally with ``-m "not db"``. In CI the connection
is the throw-away root account of the service container, not ``app`` (build report, INC-01
deviation 8); the constraints are the same.
"""

from __future__ import annotations

import pytest
from django.db import DatabaseError, connection, transaction

pytestmark = [pytest.mark.db, pytest.mark.django_db]

INSERT_USER = (
    "INSERT INTO `user_account` (login_name, display_name, role, password_hash) "
    "VALUES (%s, 'Display name', 'Reporter', 'x')"
)


def _users() -> int:
    with connection.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) FROM `user_account`")
        row = cursor.fetchone()
    assert row is not None
    return int(row[0])


def _refused(sql: str, params: list[object], constraint: str) -> None:
    with pytest.raises(DatabaseError) as error, transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(sql, params)
    text = str(error.value)
    assert "4025" in text
    assert constraint in text


@pytest.mark.tc("TC-291")
def test_a_login_name_with_a_trailing_newline_is_refused_by_the_database() -> None:
    with connection.cursor() as cursor:
        cursor.execute(INSERT_USER, ["abc"])
    assert _users() == 1
    _refused(INSERT_USER, ["abc\n"], "ck_user_login_name")
    assert _users() == 1


@pytest.mark.parametrize("name", ["ab", "has space", "tab\there", "Anonymised user 7", "ünïcode"])
def test_login_name_pattern_refuses_other_shapes(name: str) -> None:
    _refused(INSERT_USER, [name], "ck_user_login_name")
    assert _users() == 0


def test_login_name_is_unique_ignoring_case() -> None:
    with connection.cursor() as cursor:
        cursor.execute(INSERT_USER, ["Anna.Test"])
    with (
        pytest.raises(DatabaseError, match="uq_user_login_name"),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute(INSERT_USER, ["anna.test"])


def test_role_hash_and_temporary_expiry_checks() -> None:
    _refused(
        "INSERT INTO `user_account` (login_name, display_name, role, password_hash) "
        "VALUES ('abc', 'Display name', 'Owner', 'x')",
        [],
        "ck_user_role",
    )
    _refused(
        "INSERT INTO `user_account` (login_name, display_name, role) "
        "VALUES ('abc', 'Display name', 'Reporter')",
        [],
        "ck_user_password_present",
    )
    _refused(
        "INSERT INTO `user_account` (login_name, display_name, role, password_hash, "
        "must_change_password, temp_password_expires_at) "
        "VALUES ('abc', 'Display name', 'Reporter', 'x', 0, NOW())",
        [],
        "ck_user_temp_expiry",
    )


def test_updated_at_moves_when_a_row_changes() -> None:
    with connection.cursor() as cursor:
        cursor.execute(INSERT_USER, ["abc"])
        cursor.execute("UPDATE `user_account` SET updated_at = '2020-01-01 00:00:00.000000'")
        cursor.execute("UPDATE `user_account` SET display_name = 'Changed'")
        cursor.execute("SELECT updated_at > '2021-01-01' FROM `user_account`")
        row = cursor.fetchone()
    assert row is not None
    assert row[0] == 1


@pytest.mark.parametrize(
    ("sql", "constraint"),
    [
        (
            "INSERT INTO `tracker_ops`.`login_failure` (address) VALUES (%s)",
            "ck_failure_address",
        ),
        (
            "INSERT INTO `tracker_ops`.`login_throttle` (address, blocked_until) "
            "VALUES (%s, NOW(6))",
            "ck_throttle_address",
        ),
    ],
)
def test_address_columns_hold_four_or_sixteen_bytes(sql: str, constraint: str) -> None:
    for length in (4, 16):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(sql, [bytes([1]) * length])
    for length in (3, 5, 15):
        _refused(sql, [bytes([1]) * length], constraint)


def _too_long(sql: str, params: list[object], column: str) -> None:
    with pytest.raises(DatabaseError) as error, transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(sql, params)
    text = str(error.value)
    assert "1406" in text
    assert column in text


@pytest.mark.db
def test_login_name_of_65_characters_is_refused_as_too_long() -> None:
    _too_long(INSERT_USER, ["a" * 65], "login_name")
    assert _users() == 0


@pytest.mark.db
@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO `tracker_ops`.`login_failure` (address) VALUES (%s)",
        "INSERT INTO `tracker_ops`.`login_throttle` (address, blocked_until) VALUES (%s, NOW(6))",
    ],
)
def test_address_of_17_bytes_is_refused_as_too_long(sql: str) -> None:
    _too_long(sql, [bytes([1]) * 17], "address")
