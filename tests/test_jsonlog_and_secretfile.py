"""Smoke tests of the JSON log formatter, the redaction filter, *_FILE secrets and gunicorn.conf."""

from __future__ import annotations

import importlib.util
import json
import logging
from pathlib import Path

import pytest
from django.core.exceptions import ImproperlyConfigured

from tracker.jsonlog import JsonFormatter, RedactFilter, escape_control
from tracker.secretfile import read_secret

SRC = Path(__file__).resolve().parent.parent / "src"


def _record(message: str, *args: object) -> logging.LogRecord:
    return logging.LogRecord("tracker.test", logging.WARNING, __file__, 1, message, args, None)


def test_control_characters_are_escaped_so_a_value_cannot_forge_a_line() -> None:
    line = JsonFormatter().format(_record("bad\nname\r{'x': 1}\x1b[0m"))
    assert "\n" not in line
    assert json.loads(line)["message"] == "bad\\x0aname\\x0d{'x': 1}\\x1b[0m"
    assert escape_control("a\tb") == "a\\x09b"


def test_redact_filter_drops_query_strings_and_secret_values() -> None:
    record = _record("GET /items?token=abc123&x=1 password=hunter2 session: s3cr3t")
    RedactFilter().filter(record)
    text = JsonFormatter().format(record)
    for leaked in ("abc123", "hunter2", "s3cr3t", "x=1"):
        assert leaked not in text


def test_redact_filter_removes_the_request_object() -> None:
    record = _record("response %s", 404)
    record.request = object()
    RedactFilter().filter(record)
    assert not hasattr(record, "request")


def test_formatter_logs_exception_type_but_not_its_text() -> None:
    try:
        raise RuntimeError("SELECT secret FROM user")
    except RuntimeError:
        import sys

        record = logging.LogRecord("t", logging.ERROR, __file__, 1, "boom", (), sys.exc_info())
    entry = json.loads(JsonFormatter().format(record))
    assert entry["exception"] == "RuntimeError"
    assert "SELECT" not in json.dumps(entry)


def test_read_secret_returns_file_content_without_trailing_newline(tmp_path: Path) -> None:
    file = tmp_path / "s"
    file.write_text("generated-value\n", encoding="utf-8")
    assert read_secret("X_FILE", {"X_FILE": str(file)}) == "generated-value"


@pytest.mark.parametrize("case", ["unset", "missing", "empty"])
def test_read_secret_fails_closed(tmp_path: Path, case: str) -> None:
    env: dict[str, str] = {}
    if case == "missing":
        env["X_FILE"] = str(tmp_path / "nope")
    if case == "empty":
        (tmp_path / "e").write_text("\n", encoding="utf-8")
        env["X_FILE"] = str(tmp_path / "e")
    with pytest.raises(ImproperlyConfigured) as error:
        read_secret("X_FILE", env)
    assert "X_FILE" in str(error.value)


def test_gunicorn_configuration_values() -> None:
    spec = importlib.util.spec_from_file_location(
        "gunicorn_conf", SRC / "deploy" / "gunicorn.conf.py"
    )
    assert spec is not None
    assert spec.loader is not None
    conf = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(conf)
    assert (conf.worker_class, conf.workers, conf.threads) == ("gthread", 2, 4)
    assert (conf.timeout, conf.graceful_timeout, conf.max_requests) == (60, 30, 1000)
    assert conf.accesslog is None
