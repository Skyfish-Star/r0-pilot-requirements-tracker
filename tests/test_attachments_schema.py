"""Schema checks of ``attachment``, ``attachment_purge_queue`` and ``upload_attempt`` (DAT-005,
DAT-006, DAT-015); they map to no TC.

Raw SQL inside the test's rolled-back transaction, every other column valid. They need MariaDB,
so they run in CI (CD-01) and are deselected locally with ``-m "not db"``. The tables of
``tracker_ops`` are outside Django's flush, so the tests that write to them roll back.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from django.db import DatabaseError, connection, transaction

from accounts_support import make_user
from items_support import make_item

pytestmark = [pytest.mark.db, pytest.mark.django_db]

QUEUE = "`tracker_ops`.`attachment_purge_queue`"
ATTEMPT = "`tracker_ops`.`upload_attempt`"


@pytest.fixture
def ids() -> tuple[int, int]:
    """An item id and a user id."""
    user = make_user("Triager", prefix="tri")
    item = make_item(user)
    return int(item.pk), int(user.pk)


def insert_attachment(item: int, user: int, **overrides: Any) -> None:
    values: dict[str, Any] = {
        "item_id": item,
        "uuid": str(uuid.uuid4()),
        "format_code": 1,
        "size_bytes": 1000,
        "uploaded_by_id": user,
        **overrides,
    }
    columns = ", ".join(f"`{name}`" for name in values)
    marks = ", ".join(["%s"] * len(values))
    with connection.cursor() as cursor:
        cursor.execute(
            f"INSERT INTO `attachment` ({columns}) VALUES ({marks})",  # noqa: S608
            list(values.values()),
        )


def refused(statement: Any, code: str, name: str) -> None:
    with pytest.raises(DatabaseError) as error, transaction.atomic():
        statement()
    assert code in str(error.value) and name in str(error.value)


def test_a_valid_attachment_gets_its_defaults_and_is_not_removed(ids: tuple[int, int]) -> None:
    insert_attachment(*ids)
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT removed_at, removed_by_id, uploaded_at IS NOT NULL FROM `attachment`"
        )
        assert cursor.fetchone() == (None, None, 1)


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"format_code": 0}, "ck_attachment_format"),
        ({"format_code": 5}, "ck_attachment_format"),
        ({"size_bytes": 0}, "ck_attachment_size"),
        ({"size_bytes": 12_000_001}, "ck_attachment_size"),
        ({"removed_at": "2026-01-01 00:00:00"}, "ck_attachment_removed"),
    ],
)
def test_the_checks_of_the_attachment_table_refuse_bad_rows(
    ids: tuple[int, int], overrides: dict[str, Any], constraint: str
) -> None:
    refused(lambda: insert_attachment(*ids, **overrides), "4025", constraint)


def test_the_limits_themselves_are_accepted(ids: tuple[int, int]) -> None:
    for size, code in ((1, 1), (12_000_000, 4)):
        insert_attachment(*ids, size_bytes=size, format_code=code)


def test_the_uuid_is_unique_and_the_foreign_keys_restrict(ids: tuple[int, int]) -> None:
    item, user = ids
    same = str(uuid.uuid4())
    insert_attachment(item, user, uuid=same)
    refused(lambda: insert_attachment(item, user, uuid=same), "1062", "uq_attachment_uuid")
    refused(lambda: insert_attachment(item + 1000, user), "1452", "fk_attachment_item")
    refused(lambda: insert_attachment(item, user + 1000), "1452", "fk_attachment_uploader")
    refused(
        lambda: connection.cursor().execute("DELETE FROM `item` WHERE id = %s", [item]),
        "1451",
        "fk_attachment_item",
    )


def test_the_purge_delay_is_generated_48_hours_after_queueing() -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            f"INSERT INTO {QUEUE} (attachment_uuid, format_code, queued_at) "  # noqa: S608
            "VALUES (%s, 2, '2026-03-01 10:00:00.000000')",
            [str(uuid.uuid4())],
        )
        cursor.execute(f"SELECT purge_after FROM {QUEUE}")  # noqa: S608
        row = cursor.fetchone()
    assert row is not None and str(row[0]).startswith("2026-03-03 10:00:00")


def test_no_code_can_set_a_shorter_purge_delay() -> None:
    def write() -> None:
        with connection.cursor() as cursor:
            cursor.execute(
                f"INSERT INTO {QUEUE} (attachment_uuid, format_code, queued_at, purge_after) "  # noqa: S608
                "VALUES (%s, 1, NOW(6), NOW(6))",
                [str(uuid.uuid4())],
            )

    with pytest.raises(DatabaseError), transaction.atomic():
        write()


def test_the_purge_queue_takes_one_entry_per_file_and_only_the_four_formats() -> None:
    token = str(uuid.uuid4())

    def queue(file: str, code: int) -> None:
        with connection.cursor() as cursor:
            cursor.execute(
                f"INSERT INTO {QUEUE} (attachment_uuid, format_code) VALUES (%s, %s)",  # noqa: S608
                [file, code],
            )

    queue(token, 4)
    refused(lambda: queue(token, 4), "1062", "uq_purge_uuid")
    refused(lambda: queue(str(uuid.uuid4()), 0), "4025", "ck_purge_format")
    refused(lambda: queue(str(uuid.uuid4()), 5), "4025", "ck_purge_format")


def test_an_upload_attempt_holds_only_a_user_and_a_time() -> None:
    with connection.cursor() as cursor:
        cursor.execute(f"INSERT INTO {ATTEMPT} (user_id) VALUES (7)")  # noqa: S608
        cursor.execute(
            "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = 'tracker_ops' AND TABLE_NAME = 'upload_attempt' "
            "ORDER BY ORDINAL_POSITION"
        )
        assert [row[0] for row in cursor.fetchall()] == ["id", "user_id", "attempted_at"]
        cursor.execute(
            "SELECT INDEX_NAME, GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) "
            "FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = 'tracker_ops' AND TABLE_NAME = 'upload_attempt' "
            "GROUP BY INDEX_NAME"
        )
        indexes = dict(cursor.fetchall())
    assert indexes == {
        "PRIMARY": "id",
        "ix_upload_user_time": "user_id,attempted_at",
        "ix_upload_time": "attempted_at",
    }
