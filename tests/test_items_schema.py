"""Schema checks of ``priority_level`` and ``item`` (DAT-003, DAT-004); they map to no TC.

Raw SQL inside the test's rolled-back transaction, every other column valid. They need MariaDB,
so they run in CI (CD-01) and are deselected locally with ``-m "not db"``. MariaDB strict mode
raises 1406 (data too long) before a CHECK runs, so the title limit is a 1406 case and the limits
of TEXT columns are CHECK cases.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

import pytest
from django.apps import apps
from django.db import DatabaseError, connection, transaction

from accounts_support import make_user
from items.models import PriorityLevel
from items_support import ensure_levels

pytestmark = [pytest.mark.db, pytest.mark.django_db]

seed = import_module("items.migrations.0002_seed_priority_levels")


@pytest.fixture
def reporter_id() -> int:
    ensure_levels()
    return int(make_user("Reporter", prefix="rep").pk)


def insert(reporter: int, **overrides: Any) -> None:
    values: dict[str, Any] = {
        "type": "requirement",
        "title": "A title",
        "description": "A description",
        "priority_id": 1,
        "level_rank": 1,
        "reporter_id": reporter,
        **overrides,
    }
    columns = ", ".join(f"`{name}`" for name in values)
    marks = ", ".join(["%s"] * len(values))
    with connection.cursor() as cursor:
        cursor.execute(f"INSERT INTO `item` ({columns}) VALUES ({marks})", list(values.values()))  # noqa: S608


def refused(reporter: int, constraint: str, code: str = "4025", **overrides: Any) -> None:
    with pytest.raises(DatabaseError) as error, transaction.atomic():
        insert(reporter, **overrides)
    assert code in str(error.value)
    assert constraint in str(error.value)


def rows() -> int:
    with connection.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) FROM `item`")
        row = cursor.fetchone()
    assert row is not None
    return int(row[0])


def execute(statement: str, *params: Any) -> None:
    with connection.cursor() as cursor:
        cursor.execute(statement, list(params))


def test_a_valid_row_gets_the_defaults_status_new_and_version_one(reporter_id: int) -> None:
    insert(reporter_id)
    with connection.cursor() as cursor:
        cursor.execute("SELECT status, version, assignee_id, bug_steps FROM `item`")
        assert cursor.fetchone() == ("New", 1, None, None)


def test_the_four_priority_levels_are_seeded_in_list_order() -> None:
    PriorityLevel.objects.all().delete()
    seed.insert_levels(apps, None)
    seed.insert_levels(apps, None)  # idempotent
    assert list(PriorityLevel.objects.order_by("id").values_list("id", "name")) == [
        (1, "Critical"),
        (2, "High"),
        (3, "Medium"),
        (4, "Low"),
    ]
    seed.delete_levels(apps, None)
    assert PriorityLevel.objects.count() == 0


def test_priority_level_ids_are_one_to_four_and_names_are_unique() -> None:
    ensure_levels()
    for bad in (0, 5):
        with pytest.raises(DatabaseError, match="ck_priority_id"), transaction.atomic():
            execute("INSERT INTO `priority_level` (id, name) VALUES (%s, 'Extra')", bad)
    with pytest.raises(DatabaseError, match="uq_priority_name"), transaction.atomic():
        execute("UPDATE `priority_level` SET name = 'High' WHERE id = 4")


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"type": "task"}, "ck_item_type"),
        ({"type": "BUG"}, "ck_item_type"),
        ({"status": "Done"}, "ck_item_status"),
        ({"status": "new"}, "ck_item_status"),
        ({"title": ""}, "ck_item_title"),
        ({"description": ""}, "ck_item_description"),
        ({"description": "x" * 10_001}, "ck_item_description"),
        ({"type": "bug", "bug_steps": "x" * 5_001}, "ck_item_bug_len"),
        ({"type": "bug", "bug_expected": "x" * 5_001}, "ck_item_bug_len"),
        ({"type": "bug", "bug_actual": "x" * 5_001}, "ck_item_bug_len"),
        ({"type": "requirement", "bug_steps": "x"}, "ck_item_bug_only"),
        ({"type": "requirement", "bug_expected": "x"}, "ck_item_bug_only"),
        ({"type": "requirement", "bug_actual": "x"}, "ck_item_bug_only"),
        ({"level_rank": 0}, "ck_item_rank"),
        ({"level_rank": 1_000_001}, "ck_item_rank"),
        ({"version": 0}, "ck_item_version"),
        (
            {"created_at": "2025-01-02 00:00:00", "updated_at": "2025-01-01 00:00:00"},
            "ck_item_dates",
        ),
    ],
)
def test_each_check_refuses_its_value(
    reporter_id: int, overrides: dict[str, Any], constraint: str
) -> None:
    refused(reporter_id, constraint, **overrides)
    assert rows() == 0


def test_the_limits_themselves_are_accepted(reporter_id: int) -> None:
    insert(
        reporter_id,
        type="bug",
        title="t" * 200,
        description="d" * 10_000,
        bug_steps="s" * 5_000,
        bug_expected="e" * 5_000,
        bug_actual="a" * 5_000,
        level_rank=1_000_000,
    )
    emoji = "\N{GRINNING FACE}" * 200
    insert(reporter_id, title=emoji, level_rank=1)
    with connection.cursor() as cursor:
        cursor.execute("SELECT CHAR_LENGTH(title) FROM `item` WHERE level_rank = 1")
        assert cursor.fetchone() == (200,)


def test_a_title_of_201_characters_is_refused_as_too_long(reporter_id: int) -> None:
    refused(reporter_id, "title", code="1406", title="t" * 201)
    assert rows() == 0


def test_a_rank_is_unique_within_a_level_only(reporter_id: int) -> None:
    insert(reporter_id, priority_id=1, level_rank=1)
    insert(reporter_id, priority_id=2, level_rank=1)
    insert(reporter_id, priority_id=1, level_rank=2)
    with pytest.raises(DatabaseError, match="uq_item_level_rank"), transaction.atomic():
        insert(reporter_id, priority_id=1, level_rank=2)
    assert rows() == 3


def test_the_foreign_keys_refuse_an_unknown_level_and_restrict_the_deletion_of_people(
    reporter_id: int,
) -> None:
    refused(reporter_id, "fk_item_priority", code="1452", priority_id=9)
    assignee = int(make_user("Reporter", prefix="asg").pk)
    insert(reporter_id, assignee_id=assignee)
    for user_id, constraint in ((reporter_id, "fk_item_reporter"), (assignee, "fk_item_assignee")):
        with pytest.raises(DatabaseError) as error, transaction.atomic():
            execute("DELETE FROM `user_account` WHERE id = %s", user_id)
        assert "1451" in str(error.value) and constraint in str(error.value)
    with pytest.raises(DatabaseError, match="fk_item_priority"), transaction.atomic():
        execute("DELETE FROM `priority_level` WHERE id = 1")


def test_updated_at_does_not_move_when_a_row_changes(reporter_id: int) -> None:
    insert(reporter_id, created_at="2020-01-01 00:00:00", updated_at="2020-01-01 00:00:00")
    with connection.cursor() as cursor:
        cursor.execute("UPDATE `item` SET title = 'Changed'")
        cursor.execute("SELECT updated_at < '2021-01-01' FROM `item`")
        assert cursor.fetchone() == (1,)


def test_the_indexes_of_the_data_design_exist() -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT INDEX_NAME, MIN(NON_UNIQUE), GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) "
            "FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'item' GROUP BY INDEX_NAME"
        )
        found = {
            name: (int(non_unique), columns) for name, non_unique, columns in cursor.fetchall()
        }
    assert found["uq_item_level_rank"] == (0, "priority_id,level_rank")
    assert found["ix_item_status_prio_rank"] == (1, "status,priority_id,level_rank")
    assert found["ix_item_updated_at"] == (1, "updated_at")
    assert (
        "reporter_id" in found["fk_item_reporter"][1]
        and "assignee_id" in found["fk_item_assignee"][1]
    )
