"""TC-292 and TC-293: CHECK constraints of ``audit_log`` and ``action_token`` (DAT-007, DAT-014).

Raw SQL inside the test's rolled-back transaction, every other column valid. They need MariaDB,
so they run in CI (CD-01) and are deselected locally with ``-m "not db"``. In CI the connection
is the throw-away root account of the service container, not ``app`` (build report, INC-01
deviation 8); the constraints are the same.
"""

from __future__ import annotations

import pytest
from django.db import DatabaseError, connection, transaction

INSERT_AUDIT = (
    "INSERT INTO `tracker_audit`.`audit_log` "
    "(actor_type, actor_user_id, action, outcome, detail) "
    "VALUES ('user', 1, 'item_edit', 'success', %s)"
)
INSERT_TOKEN = (
    "INSERT INTO `tracker_ops`.`action_token` "
    "(token_hash, user_id, purpose, target_id, expires_at) "
    "VALUES (%s, %s, 'new_user', NULL, DATE_ADD(CURRENT_TIMESTAMP(6), INTERVAL 5 MINUTE))"
)

HEX64 = "0123456789abcdef" * 4


def _count(table: str) -> int:
    queries = {
        "audit": "SELECT COUNT(*) FROM `tracker_audit`.`audit_log`",
        "token": "SELECT COUNT(*) FROM `tracker_ops`.`action_token`",
    }
    with connection.cursor() as cursor:
        cursor.execute(queries[table])
        row = cursor.fetchone()
    assert row is not None
    return int(row[0])


def _refused(sql: str, params: list[object], constraint: str) -> None:
    with pytest.raises(DatabaseError) as error, transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(sql, params)
    text = str(error.value)
    assert "4025" in text
    assert constraint in text


@pytest.mark.tc("TC-292")
@pytest.mark.db
@pytest.mark.django_db
def test_audit_detail_accepts_field_names_only() -> None:
    with connection.cursor() as cursor:
        cursor.execute(INSERT_AUDIT, ["title,description"])
    assert _count("audit") == 1
    _refused(INSERT_AUDIT, ["title\n"], "ck_audit_detail")
    _refused(INSERT_AUDIT, ["Title"], "ck_audit_detail")
    assert _count("audit") == 1


@pytest.mark.tc("TC-293")
@pytest.mark.db
@pytest.mark.django_db
def test_action_token_hash_is_64_lower_case_hex_characters() -> None:
    with connection.cursor() as cursor:
        cursor.execute(INSERT_TOKEN, [HEX64, 1])
    assert _count("token") == 1
    _refused(INSERT_TOKEN, [HEX64[:63] + "\n", 2], "ck_token_hash")
    _refused(INSERT_TOKEN, [HEX64.upper(), 3], "ck_token_hash")
    assert _count("token") == 1
