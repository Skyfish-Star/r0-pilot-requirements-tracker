"""The anonymisation ledger (MOD-010, SEC-081, SEC-093, ADR-005).

An append-only text file ``anonymisations.jsonl`` on the named volume ``ledger``. Each line is
``{"user_id": N, "date": "<UTC time>"}`` and holds nothing personal. A line is appended only
after the anonymisation transaction has committed (``transaction.on_commit``), so a failed commit
never leaves a line (TM-008). Nothing from the ledger is applied without the operator's
confirmation (``post_restore``, INC-13); this module only writes and reads it.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

from django.conf import settings


def ledger_path() -> Path:
    return Path(str(settings.TRACKER_LEDGER_PATH))


def append(user_id: int, when: datetime | None = None) -> None:
    """Append one line, flush it and ``fsync`` before returning (append mode, never rewritten)."""
    moment = (when or datetime.now(UTC)).astimezone(UTC)
    line = json.dumps(
        {"user_id": int(user_id), "date": moment.strftime("%Y-%m-%dT%H:%M:%SZ")},
        separators=(", ", ": "),
    )
    descriptor = os.open(ledger_path(), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o640)
    with os.fdopen(descriptor, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def read_all() -> list[tuple[int, str]]:
    """Every ledger line as ``(user_id, date)``; a missing file is an empty ledger.

    A line that is not a JSON object with an integer ``user_id`` and a text ``date`` raises
    ``ValueError``: a damaged ledger must be seen by the operator, never skipped.
    """
    path = ledger_path()
    if not path.exists():
        return []
    entries: list[tuple[int, str]] = []
    with path.open(encoding="utf-8") as handle:
        for number, raw in enumerate(handle, start=1):
            if not raw.strip():
                continue
            try:
                record = json.loads(raw)
            except json.JSONDecodeError as error:
                raise ValueError(f"ledger line {number} is not valid") from error
            user_id = record.get("user_id") if isinstance(record, dict) else None
            date = record.get("date") if isinstance(record, dict) else None
            if (
                not isinstance(user_id, int)
                or isinstance(user_id, bool)
                or not isinstance(date, str)
            ):
                raise ValueError(f"ledger line {number} is not valid")
            entries.append((user_id, date))
    return entries
