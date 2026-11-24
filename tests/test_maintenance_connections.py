"""INC-12 unit test of the job-alias bypass in ``maintenance_support`` (no database server).

``maintenance_accounts`` must let the two job aliases connect inside a Django test case while every
other undeclared alias stays refused. This test builds the same situation without a server: it
unblocks the database as pytest-django does, starts a ``TransactionTestCase`` class (Django then
wraps ``ensure_connection`` and the connections of the aliases that exist), adds a job alias
afterwards as the fixture does, and records the call that would open the connection.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from typing import Any

import pytest
from django.db import connections
from django.test import TransactionTestCase
from django.test.testcases import DatabaseOperationForbidden

from maintenance_support import OPS_ALIAS, allow_job_aliases

OTHER_ALIAS = "undeclared_other"


@pytest.fixture
def case(django_db_blocker: Any) -> Iterator[type[TransactionTestCase]]:
    """A test case class that declares only ``default``, with one undeclared alias present."""
    with django_db_blocker.unblock():
        connections.settings[OTHER_ALIAS] = copy.deepcopy(connections.settings["default"])
        test_case = type("Declared", (TransactionTestCase,), {"databases": {"default"}})
        test_case.setUpClass()
        try:
            yield test_case
        finally:
            connections.settings.pop(OPS_ALIAS, None)
            if hasattr(connections._connections, OPS_ALIAS):
                del connections[OPS_ALIAS]
            test_case.tearDownClass()
            del connections[OTHER_ALIAS]
            connections.settings.pop(OTHER_ALIAS)


def test_only_the_job_aliases_pass_the_declared_databases_check(
    case: type[TransactionTestCase],
    monkeypatch: pytest.MonkeyPatch,
    django_db_blocker: Any,
) -> None:
    opened: list[str] = []
    wrapper = type(connections["default"])
    monkeypatch.setattr(wrapper, "connect", lambda self: opened.append(self.alias))
    # The job alias is added after the class started, as ``maintenance_accounts`` adds it.
    connections.settings[OPS_ALIAS] = copy.deepcopy(connections.settings["default"])

    with pytest.raises(DatabaseOperationForbidden, match=OPS_ALIAS):
        connections[OPS_ALIAS].ensure_connection()  # Django's check, before the bypass
    assert opened == []

    with monkeypatch.context() as patch:
        allow_job_aliases(patch, django_db_blocker)
        connections[OPS_ALIAS].ensure_connection()  # reaches the real method: connect is called
        assert opened == [OPS_ALIAS]
        with pytest.raises(DatabaseOperationForbidden, match=OTHER_ALIAS):
            connections[OTHER_ALIAS].ensure_connection()  # any other alias is still refused
        assert opened == [OPS_ALIAS]
