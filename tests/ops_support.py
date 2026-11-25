"""Helpers of the INC-13 tests: the ``ops_state`` rows, the ledger file, ``backup.json``, commands.

``ops_state`` lives in the fixed schema ``tracker_ops``, which Django never flushes (see
``conftest``). A test that changes its rows must put the seed back, because an empty or odd table
closes the restore gate for every later test (fail closed). ``reset_ops_state`` does that and is
also run by ``clean_ops_tables``. Every value is generated.

The fixtures here are registered through ``pytest_plugins`` in ``conftest`` so that a test module
can name them; ``pytest --fixtures <module>`` lists them without a database.
"""

from __future__ import annotations

import io
import json
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any
from wsgiref.util import setup_testing_defaults

import pytest
from django.core.management import load_command_class
from django.db import connection

SEED = (
    ("restore_state", "clear"),
    ("restore_reason", "none"),
    ("ledger_review", "reviewed"),
)
DELETE_ALL = "DELETE FROM `tracker_ops`.`ops_state`"
INSERT_ROW = "INSERT INTO `tracker_ops`.`ops_state` (name, value) VALUES (%s, %s)"


def reset_ops_state() -> None:
    """Back to the rows of ``opsmgmt.0001_initial``: the three gate rows, no baseline."""
    with connection.cursor() as cursor:
        cursor.execute(DELETE_ALL)
        for name, value in SEED:
            cursor.execute(INSERT_ROW, [name, value])


def set_rows(**rows: str | None) -> None:
    """Set each named row to the value, or delete it for ``None`` (raw SQL, like the operator)."""
    with connection.cursor() as cursor:
        for name, value in rows.items():
            cursor.execute("DELETE FROM `tracker_ops`.`ops_state` WHERE name = %s", [name])
            if value is not None:
                cursor.execute(INSERT_ROW, [name, value])


def read_rows() -> dict[str, str]:
    with connection.cursor() as cursor:
        cursor.execute("SELECT name, value FROM `tracker_ops`.`ops_state` ORDER BY name")
        return {str(name): str(value) for name, value in cursor.fetchall()}


def stamp(moment: datetime) -> str:
    """The 26-character UTC text of ``max_updated_seen``."""
    return moment.strftime("%Y-%m-%d %H:%M:%S.%f")


def wsgi_get(path: str) -> tuple[str, bytes]:
    """GET through the real WSGI application, which answers ``/healthz`` before Django."""
    from tracker.wsgi import application

    environ: dict[str, object] = {
        "REQUEST_METHOD": "GET",
        "PATH_INFO": path,
        "HTTP_HOST": "testserver",
    }
    setup_testing_defaults(environ)
    captured: list[str] = []

    def start_response(status: str, headers: list[tuple[str, str]], exc_info: object = None) -> Any:
        captured.append(status)
        return lambda data: None

    result = application(environ, start_response)
    try:
        body = b"".join(result)
    finally:
        close = getattr(result, "close", None)
        if close is not None:
            close()  # WSGI: the server closes the iterable
    return captured[0], body


@pytest.fixture
def ledger_file(settings: Any, tmp_path: Path) -> Path:
    """A temporary ledger file (it does not exist until a line is appended)."""
    path = tmp_path / "anonymisations.jsonl"
    settings.TRACKER_LEDGER_PATH = str(path)
    return path


@pytest.fixture
def backup_file(settings: Any, tmp_path: Path) -> Callable[..., Path]:
    """Write a ``backup.json`` stub; the setting points at it."""
    path = tmp_path / "backup.json"
    settings.TRACKER_BACKUP_STATUS_PATH = str(path)

    def write(result: str, last_success: datetime | None) -> Path:
        body = {
            "result": result,
            "time": "2026-11-24T01:30:00Z",
            "last_success": last_success.strftime("%Y-%m-%dT%H:%M:%SZ") if last_success else None,
        }
        path.write_text(json.dumps(body), encoding="utf-8")
        return path

    return write


@pytest.fixture
def restore_command(monkeypatch: pytest.MonkeyPatch) -> Callable[..., tuple[int, str, str]]:
    """Run an operator command; ``answer`` is what the operator types at the prompt."""

    def run(name: str, *args: str, answer: str | None = None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        if answer is not None:
            monkeypatch.setattr("sys.stdin", io.StringIO(answer + "\n"))
        command = type(load_command_class("opsmgmt", name))(stdout=out, stderr=err)
        try:
            command.run_from_argv(["manage.py", name, *args])
        except SystemExit as stop:
            return int(stop.code or 0), out.getvalue(), err.getvalue()
        return 0, out.getvalue(), err.getvalue()

    return run


@pytest.fixture
def seeded_ops_state(transactional_db: None) -> Iterator[None]:
    """The seed before and after a test that works on committed rows (a transactional test)."""
    reset_ops_state()
    yield
    reset_ops_state()
