"""TC-328: every migration is reversible (NFR-010, NFR-011, THR-042, DAT-012, DAT-013).

Needs MariaDB, so it runs in CI (CD-01) as the root account of the service container. The test
runs the real ``migrate`` command in the process of the test, on the test database and the fixed
schemas ``tracker_ops`` and ``tracker_audit`` that ``conftest.py`` creates, as TC-305 does. Every
step either ends normally (exit status 0 of the command) or raises ``CommandError``, which fails
the test with the name of the step. The schemas end in the state they started in.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from django.core.management import call_command
from django.db import connection
from django.db.migrations.loader import MigrationLoader

from ops_support import SEED, read_rows

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
]

# Schema-qualified tables live in the two fixed schemas; ``DATABASE()`` is the test database.
TABLES = (
    "SELECT table_schema, table_name FROM information_schema.tables "
    "WHERE table_schema IN (DATABASE(), 'tracker_ops', 'tracker_audit') "
    "ORDER BY table_schema, table_name"
)


@dataclass(frozen=True)
class Step:
    app: str
    target: str  # the migration to go back to, or "zero"
    undone: str  # the migration this step unapplies


def table_list() -> list[tuple[str, str]]:
    with connection.cursor() as cursor:
        cursor.execute(TABLES)
        return [(str(schema), str(table)) for schema, table in cursor.fetchall()]


def backward_steps() -> list[Step]:
    """One step per applied migration, newest first, so that dependents go before what they need."""
    loader = MigrationLoader(connection)
    forward: list[tuple[str, str]] = []
    for leaf in sorted(loader.graph.leaf_nodes()):
        for node in loader.graph.forwards_plan(leaf):
            if node not in forward:
                forward.append(node)
    applied = [node for node in forward if node in loader.applied_migrations]
    steps: list[Step] = []
    for app, name in reversed(applied):
        earlier = [n for a, n in applied if a == app]
        position = earlier.index(name)
        steps.append(Step(app, earlier[position - 1] if position else "zero", name))
    return steps


@pytest.mark.tc("TC-328")
def test_every_migration_goes_back_one_step_at_a_time_to_zero_and_forward_again() -> None:
    call_command("migrate", verbosity=0, interactive=False)
    tables_before = table_list()
    assert tables_before, "the migrated database has no tables"
    steps = backward_steps()
    assert len(steps) >= 12, "the data design lists at least twelve migrations of the project"

    results: list[tuple[str, str]] = []
    try:
        for step in steps:
            try:
                call_command("migrate", step.app, step.target, verbosity=0, interactive=False)
            except Exception as error:  # the failing step is the finding
                pytest.fail(
                    f"migrate {step.app} {step.target} (undoing {step.undone}) failed: {error!r}"
                )
            results.append((f"{step.app} {step.target}", "exit 0"))
        assert all(code == "exit 0" for _, code in results)
        assert len(results) == len(steps)
        loader = MigrationLoader(connection)
        project_applied = [n for n in loader.applied_migrations if n[0] in {s.app for s in steps}]
        assert project_applied == [], "every app is at zero"
        left = [t for t in table_list() if t[1] != "django_migrations"]
        assert left == [], f"tables left after the last step: {left}"
    finally:
        call_command("migrate", verbosity=0, interactive=False)

    assert table_list() == tables_before, "the table list after the forward run differs"
    assert read_rows() == dict(SEED), "the ops_state rows are not the three seeded rows (TC-305)"
