"""Shared test setup.

The ``tracker_ops`` and ``tracker_audit`` schemas are fixed names (ADR-005), not test-prefixed
like ``test_tracker``. The fixture below creates them before the test database is built and drops
them afterwards. It runs only for tests that need the database, uses the connection settings of
``tracker.settings_test`` (CI: the throw-away root account of the service container) and must
never point at a database that holds real data.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import pytest
from django.conf import settings

from dbguard import check_reset_allowed

SCHEMAS = ("tracker_ops", "tracker_audit")


def _connect() -> Any:
    import MySQLdb

    db = settings.DATABASES["default"]
    return MySQLdb.connect(
        host=db["HOST"], port=int(db["PORT"]), user=db["USER"], passwd=db["PASSWORD"]
    )


@pytest.fixture(scope="session")
def django_db_modify_db_settings(
    django_db_modify_db_settings_parallel_suffix: None,
) -> Iterator[None]:
    check_reset_allowed(os.environ)
    connection = _connect()
    cursor = connection.cursor()
    for schema in SCHEMAS:
        cursor.execute(f"DROP DATABASE IF EXISTS `{schema}`")  # noqa: S608
        cursor.execute(f"CREATE DATABASE `{schema}` CHARACTER SET utf8mb4")
    connection.commit()
    try:
        yield
    finally:
        for schema in SCHEMAS:
            cursor.execute(f"DROP DATABASE IF EXISTS `{schema}`")  # noqa: S608
        connection.commit()
        connection.close()
