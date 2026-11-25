"""The backup status reader (MOD-011, API-032, REQ-070, UC-028).

The backup job (MOD-012, INC-14) writes ``backup.json`` into the volume ``backup_status``, which
the app mounts read-only. This module only reads it. The file is one JSON object:

- ``result``: ``success`` or ``failure``, the outcome of the latest run;
- ``last_success``: UTC time (``YYYY-MM-DDTHH:MM:SSZ``) of the latest successful run, or null;
- other keys written by the job (counts, the manifest hash) are ignored here.

The screen shows a warning when the latest run failed or the last success is more than 26 hours
old, with the time of that last success (``msg.backup_warning``), and a different warning when no
success was ever recorded (``msg.backup_none``). A missing, unreadable or malformed file counts as
"no success recorded": an unreadable status never hides a missing backup.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from django.conf import settings
from django.utils import timezone

logger = logging.getLogger("tracker.backup")

MAX_AGE: Final = timedelta(hours=26)
_MAX_BYTES: Final = 65536

OK: Final = "ok"
WARNING: Final = "warning"  # a failed run, or the last success is older than 26 hours
NONE: Final = "none"  # no success recorded


@dataclass(frozen=True)
class BackupStatus:
    state: str
    last_success: datetime | None


def status_path() -> Path:
    return Path(str(settings.TRACKER_BACKUP_STATUS_PATH))


def _load() -> dict[str, Any] | None:
    try:
        with status_path().open("rb") as handle:
            raw = handle.read(_MAX_BYTES + 1)
    except OSError:
        return None
    if len(raw) > _MAX_BYTES:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _moment(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment.astimezone(UTC) if moment.tzinfo is not None else None


def evaluate(data: dict[str, Any] | None, now: datetime) -> BackupStatus:
    """The status for the parsed file ``data`` at time ``now`` (pure)."""
    if data is None:
        return BackupStatus(NONE, None)
    last_success = _moment(data.get("last_success"))
    if last_success is None:
        return BackupStatus(NONE, None)
    if data.get("result") != "success" or now - last_success > MAX_AGE:
        return BackupStatus(WARNING, last_success)
    return BackupStatus(OK, last_success)


def read() -> BackupStatus:
    """Read ``backup.json`` and apply the 26-hour rule; a failed run is also logged."""
    data = _load()
    if data is not None and data.get("result") != "success":
        logger.warning("backup status: the latest backup run did not succeed")
    return evaluate(data, timezone.now())
