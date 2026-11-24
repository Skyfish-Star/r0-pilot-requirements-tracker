"""Helpers of the INC-12 tests: the maintenance database accounts, command runs, queue rows.

The maintenance jobs run as the accounts ``maint`` (SELECT and DELETE on ``tracker_ops``) and
``audit_retention`` (SELECT and DELETE on ``tracker_audit``). ``maintenance_accounts`` creates two
throw-away accounts with exactly those grants on the test server and points the jobs at them, so a
job that tried to INSERT or UPDATE would be refused by the server, as in production. Every
password and name is generated; the accounts are dropped at the end of the test.

The test server is the throw-away MariaDB service of the CI workflow (CD-01); the fixture needs
an account that may create users, which is the ``root`` account of that service.
"""

from __future__ import annotations

import copy
import io
import secrets
import uuid
from collections.abc import Iterator
from datetime import datetime
from typing import Any

import pytest
from django.core.management import load_command_class
from django.db import connection, connections
from django.db.backends.base.base import BaseDatabaseWrapper

from attachments import files
from attachments.models import PurgeQueueEntry

OPS_ALIAS = "maint_test"
AUDIT_ALIAS = "audit_retention_test"
_ACCOUNTS = (
    (OPS_ALIAS, "maint_test", "tracker_ops"),
    (AUDIT_ALIAS, "audit_retention_test", "tracker_audit"),
)


def _drop_accounts() -> None:
    with connection.cursor() as cursor:
        for _, user, _ in _ACCOUNTS:
            cursor.execute("DROP USER IF EXISTS %s@'%%'", [user])


def allow_job_aliases(monkeypatch: pytest.MonkeyPatch, django_db_blocker: Any) -> None:
    """Let the two job aliases connect inside a Django test case (undone by ``monkeypatch``).

    ``BaseDatabaseWrapper.ensure_connection`` is wrapped twice while a database test runs:
    pytest-django swaps it for a blocker or for the real method (``unblock``), and Django's test
    case wraps whatever is there with a check that refuses undeclared aliases. The real method is
    the one pytest-django saved (``django_db_blocker._real_ensure_connection``): reading the
    class attribute at import time would return the blocker instead.
    """
    real = django_db_blocker._real_ensure_connection
    assert real is not None and real is not django_db_blocker._blocking_wrapper
    guarded = BaseDatabaseWrapper.ensure_connection

    def ensure_connection(self: Any, *args: Any, **kwargs: Any) -> None:
        if self.alias in (OPS_ALIAS, AUDIT_ALIAS):
            real(self, *args, **kwargs)
        else:
            guarded(self, *args, **kwargs)

    monkeypatch.setattr(BaseDatabaseWrapper, "ensure_connection", ensure_connection)


@pytest.fixture
def maintenance_accounts(
    transactional_db: None,
    settings: Any,
    monkeypatch: pytest.MonkeyPatch,
    django_db_blocker: Any,
) -> Iterator[None]:
    """Accounts with the grants of ``maint`` and ``audit_retention``; the jobs connect with them.

    Django's test case refuses a first connection to any alias in ``settings.DATABASES`` that the
    test did not declare in ``databases``. These two aliases exist only while this fixture runs,
    so they cannot be declared (the declaration is validated, and a test database would be built
    for it, before the fixture can add them). The refusal is lifted for these two aliases only:
    every other alias keeps Django's check.
    """
    allow_job_aliases(monkeypatch, django_db_blocker)
    _drop_accounts()
    password = secrets.token_urlsafe(24)
    with connection.cursor() as cursor:
        for _, user, _ in _ACCOUNTS:
            cursor.execute("CREATE USER %s@'%%' IDENTIFIED BY %s", [user, password])
        cursor.execute("GRANT SELECT, DELETE ON `tracker_ops`.* TO %s@'%%'", ["maint_test"])
        cursor.execute(
            "GRANT SELECT, DELETE ON `tracker_audit`.* TO %s@'%%'", ["audit_retention_test"]
        )
    base = connections.settings["default"]
    for alias, user, schema in _ACCOUNTS:
        entry = copy.deepcopy(base)
        entry.update(USER=user, PASSWORD=password, NAME=schema, ATOMIC_REQUESTS=False)
        entry["OPTIONS"] = {"charset": "utf8mb4"}
        connections.settings[alias] = entry
    settings.TRACKER_MAINT_OPS_ALIAS = OPS_ALIAS
    settings.TRACKER_MAINT_AUDIT_ALIAS = AUDIT_ALIAS
    try:
        yield
    finally:
        for alias, _, _ in _ACCOUNTS:
            connections[alias].close()
            del connections[alias]
            connections.settings.pop(alias, None)
        _drop_accounts()


def run_command(name: str, *args: str, app: str = "maintenance") -> tuple[int, str, str]:
    """Run a command as ``manage.py`` does; return ``(exit code, stdout, stderr)``.

    ``run_from_argv`` turns a ``CommandError`` into exit code 1, as the operator sees it.
    """
    out, err = io.StringIO(), io.StringIO()
    command = type(load_command_class(app, name))(stdout=out, stderr=err)
    try:
        command.run_from_argv(["manage.py", name, *args])
    except SystemExit as stop:
        return int(stop.code or 0), out.getvalue(), err.getvalue()
    return 0, out.getvalue(), err.getvalue()


def queue_row(
    queued_at: datetime, *, token: uuid.UUID | None = None, format_code: int = 1
) -> PurgeQueueEntry:
    """A purge queue row queued at ``queued_at`` (``purge_after`` is generated by the server)."""
    return PurgeQueueEntry.objects.create(
        attachment_uuid=token or uuid.uuid4(), format_code=format_code, queued_at=queued_at
    )


def write_final(token: uuid.UUID, format_code: int = 1, data: bytes = b"x") -> Any:
    """Write the final file of ``token`` into the attachment root; return its path."""
    path = files.final_path(token, format_code)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path
