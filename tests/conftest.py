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

# Fixtures of the support modules that tests need by name.
pytest_plugins = ["maintenance_support", "ops_support"]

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


# Tables of the fixed schemas. Django's flush after a transactional test lists only tables of
# the connected database, so these (schema-qualified) tables are never flushed and rows from one
# test would reach the next. Rows written through a separate connection (refusal audit events)
# are also outside any rollback. Tests that write them request ``clean_ops_tables``.
_OPS_TABLES = (
    "`tracker_ops`.`session`",
    "`tracker_ops`.`login_failure`",
    "`tracker_ops`.`login_throttle`",
    "`tracker_ops`.`pending_login`",
    "`tracker_ops`.`action_token`",
    "`tracker_ops`.`upload_attempt`",
    "`tracker_ops`.`attachment_purge_queue`",
    "`tracker_audit`.`audit_log`",
)


def _wipe_ops_tables() -> None:
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM `recovery_code`")
        for table in _OPS_TABLES:
            cursor.execute(f"DELETE FROM {table}")  # noqa: S608 - fixed names, test database
    # ``ops_state`` is not emptied: an empty table closes the restore gate for every later test
    # (fail closed). It goes back to the three rows ``opsmgmt.0001_initial`` seeds.
    from ops_support import reset_ops_state

    reset_ops_state()


@pytest.fixture
def clean_ops_tables(transactional_db: None) -> Iterator[None]:
    _wipe_ops_tables()
    yield
    _wipe_ops_tables()


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Any:
    """A frozen ``timezone.now``; the test advances it instead of waiting."""
    from django.utils import timezone

    from accounts_support import Clock

    frozen = Clock()
    monkeypatch.setattr(timezone, "now", frozen)
    return frozen


@pytest.fixture(autouse=True)
def _no_real_breach_service(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test reaches the real Pwned Passwords service (ADR-012); ``breach`` fakes it."""
    from accounts import passwords

    class Refused:
        def __init__(self, *args: object, **kwargs: object) -> None:
            raise AssertionError("a test tried to call the real breached-password service")

    monkeypatch.setattr(passwords, "HTTPSConnection", Refused)


@pytest.fixture
def breach(monkeypatch: pytest.MonkeyPatch) -> Any:
    """A fake breach service: an empty range answer unless the test sets ``body`` or ``error``."""
    from accounts import passwords
    from accounts_support import FakeBreachService

    service = FakeBreachService()
    monkeypatch.setattr(passwords, "HTTPSConnection", service.connection_class())
    return service


@pytest.fixture(autouse=True)
def _gate_needs_the_database(request: pytest.FixtureRequest, settings: Any) -> None:
    """Tests that carry no ``db`` marker cannot read ``ops_state``, so they run without the gate.

    The restore gate reads the table on every request (MOD-001). A test that sends a request but
    may not touch the database (the error-page and header smoke tests) would otherwise fail on the
    first request. Every test that does use the database carries ``db`` and runs with the real
    gate and the seeded ``ops_state`` rows.
    """
    if request.node.get_closest_marker("db") is None:
        settings.MIDDLEWARE = [m for m in settings.MIDDLEWARE if "RestoreGate" not in m]


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip the compose-stack tests unless the compose job asks for them (CD-04).

    The normal test job has no stack to start: it shows these tests as skipped. The compose job of
    the CI workflow sets ``TRACKER_COMPOSE_TESTS=1`` after it has built the images.
    """
    if os.environ.get("TRACKER_NETWORK_TESTS") != "1":
        skip_network = pytest.mark.skip(reason="needs the network; set TRACKER_NETWORK_TESTS=1")
        for item in items:
            if item.get_closest_marker("network") is not None:
                item.add_marker(skip_network)
    if os.environ.get("TRACKER_E2E_TESTS") != "1":
        skip_e2e = pytest.mark.skip(
            reason="needs the CI stack and a browser; set TRACKER_E2E_TESTS=1"
        )
        for item in items:
            if item.get_closest_marker("e2e") is not None:
                item.add_marker(skip_e2e)
    if os.environ.get("TRACKER_STACK_TESTS") != "1":
        skip_stack = pytest.mark.skip(reason="needs the CI stack; set TRACKER_STACK_TESTS=1")
        for item in items:
            if item.get_closest_marker("stack") is not None:
                item.add_marker(skip_stack)
    if os.environ.get("TRACKER_COMPOSE_TESTS") == "1":
        return
    skip = pytest.mark.skip(reason="needs the compose stack; set TRACKER_COMPOSE_TESTS=1 (CD-04)")
    for item in items:
        if item.get_closest_marker("compose") is not None:
            item.add_marker(skip)
