"""JSON logging with redaction (MOD-001, SEC-035, SEC-048).

``RedactFilter`` drops request bodies, query strings, cookies and headers and masks values of
secret-like names. ``JsonFormatter`` writes one JSON line and escapes control characters so a
request value cannot forge a log line. Exceptions are logged by type and location only, because
exception text can carry SQL or user data.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_QUERY = re.compile(r"\?\S*")
_SECRET_PAIR = re.compile(
    r"(?i)\b([\w-]*(?:password|passwd|secret|token|key|cookie|authorization|session|csrf|code)"
    r"[\w-]*)\s*[=:]\s*\S+"
)
_DROPPED_ATTRIBUTES = ("request", "response", "headers", "cookies", "body", "args_request")


def escape_control(text: str) -> str:
    """Replace every control character with a visible ``\\xNN`` escape."""
    return _CONTROL.sub(lambda m: f"\\x{ord(m.group()):02x}", text)


class RedactFilter(logging.Filter):
    """Remove request objects, query strings and secret-like values from a record."""

    def filter(self, record: logging.LogRecord) -> bool:
        for name in _DROPPED_ATTRIBUTES:
            if hasattr(record, name):
                delattr(record, name)
        message = record.getMessage()
        message = _QUERY.sub("?[redacted]", message)
        message = _SECRET_PAIR.sub(r"\1=[redacted]", message)
        record.msg = message
        record.args = None
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line with a fixed set of fields."""

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, tz=UTC).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": escape_control(record.getMessage()),
        }
        error_id = getattr(record, "error_id", None)
        if error_id:
            entry["error_id"] = escape_control(str(error_id))
        if record.exc_info and record.exc_info[0] is not None:
            entry["exception"] = record.exc_info[0].__name__
            tb = record.exc_info[2]
            while tb is not None and tb.tb_next is not None:
                tb = tb.tb_next
            if tb is not None:
                entry["where"] = (
                    f"{tb.tb_frame.f_code.co_filename.rsplit('/', 1)[-1]}:{tb.tb_lineno}"
                )
        return json.dumps(entry, ensure_ascii=True, separators=(",", ":"))
