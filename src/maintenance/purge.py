"""The purge of removed attachments and of stale staging files (API-040, MOD-013, DAT-006).

Queue rows hold a uuid and a format code, never a path (TM-027). A path is built only by
``attachments.files.final_path`` and ``attachments.files.part_path`` from a uuid4 and a format
code of ``attachments.files.EXTENSIONS``, so it always has the form ``<aa>/<uuid4>.<ext>`` or
``incoming/<uuid4>.part`` under the attachment root. On top of that every file is checked before
it is deleted: its folder must resolve to the expected folder under the real root, and the file
itself must be a regular file and not a link. A link is never followed and never deleted through;
the row is reported as bad and kept.

Per queue row, in one short transaction on the ``maint`` connection: lock the row, delete the
file, delete the row, commit. A file is therefore deleted only for a row that exists and is locked,
and the row goes in the same commit. If the commit fails after the file went, the row stays and the
next run finds the file gone and deletes the row (a file already gone is success: it is the state
the row asks for). The whole job holds a server-side lock (``job_lock``), so two runs cannot work
at once; the second one says so and does nothing.
"""

from __future__ import annotations

import logging
import os
import stat
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from django.db import DatabaseError, connections, transaction

from attachments import files

logger = logging.getLogger("tracker.maintenance")

STAGING_MAX_AGE_SECONDS: Final = 3600
BATCH: Final = 500

_DUE: Final = (
    "SELECT id, attachment_uuid, format_code FROM `tracker_ops`.`attachment_purge_queue` "
    "WHERE purge_after <= %s AND id > %s ORDER BY id LIMIT %s"
)
_LOCK_ROW: Final = "SELECT id FROM `tracker_ops`.`attachment_purge_queue` WHERE id = %s FOR UPDATE"
_DELETE_ROW: Final = "DELETE FROM `tracker_ops`.`attachment_purge_queue` WHERE id = %s"

# What ``process_row`` did.
PURGED: Final = "purged"  # the file was deleted and the row removed
GONE: Final = "gone"  # the file was already absent; the row was removed
ABSENT: Final = "absent"  # the row was already removed by someone else; nothing to do


class BadRow(Exception):  # noqa: N818 - a signal, not an error type
    """A queue row or a file that does not follow the path rules; nothing is deleted for it."""


@dataclass
class PurgeResult:
    purged: int = 0
    already_gone: int = 0
    bad: int = 0  # reported and kept
    errors: int = 0  # a file or database error; the row is kept for the next run
    staging_deleted: int = 0
    staging_skipped: int = 0  # a staging name that is a link or not a regular file; left alone


def as_token(value: Any) -> uuid.UUID:
    """The uuid of a queue row; only a version 4 uuid is accepted."""
    try:
        if isinstance(value, uuid.UUID):
            token = value
        elif isinstance(value, bytes | bytearray | memoryview):
            raw = bytes(value)
            token = uuid.UUID(bytes=raw) if len(raw) == 16 else uuid.UUID(raw.decode("ascii"))
        else:
            token = uuid.UUID(str(value))
    except (ValueError, UnicodeDecodeError):
        raise BadRow from None
    if token.version != 4 or token.variant != uuid.RFC_4122:
        raise BadRow
    return token


def real_root() -> Path:
    """The attachment root with links resolved. A missing root aborts the job (``OSError``).

    If the volume were not mounted every file would look gone and every row would be deleted, so
    the job refuses to run instead.
    """
    root = Path(files.attachment_root()).resolve(strict=True)
    if not root.is_dir():
        raise NotADirectoryError("the attachment root is not a directory")
    return root


def remove_final(token: uuid.UUID, format_code: int, root: Path) -> bool:
    """Delete ``<aa>/<uuid4>.<ext>``; True if a file was deleted, False if it was already gone.

    ``BadRow`` if the format code is outside the allowlist, the folder does not resolve to the
    expected folder under ``root`` (a link in the way), or the name is not a regular file.
    """
    if format_code not in files.EXTENSIONS:
        raise BadRow
    path = files.final_path(token, format_code)
    if path.parent.resolve() != root / path.parent.name:
        raise BadRow
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(mode):
        raise BadRow
    path.unlink()
    return True


def sweep_incoming(now_ts: float, root: Path) -> tuple[int, int]:
    """Delete ``incoming/<uuid4>.part`` files older than one hour (DC-002).

    Returns ``(deleted, skipped)``. Only names of the exact staging form are looked at; any other
    name (``notes.txt``, a part file whose name is not a canonical uuid4) is left alone. A link or
    a non-regular file with a staging name is skipped, never followed. ``BadRow`` if the folder
    itself is not the real ``incoming`` folder under the root.
    """
    folder = Path(files.attachment_root()) / files.INCOMING
    if not folder.exists() and not folder.is_symlink():
        return 0, 0
    if folder.is_symlink() or folder.resolve() != root / files.INCOMING:
        raise BadRow
    cutoff = now_ts - STAGING_MAX_AGE_SECONDS
    deleted = skipped = 0
    with os.scandir(folder) as entries:
        names = sorted(entry.name for entry in entries)
    for name in names:
        stem = name.removesuffix(".part")
        if stem == name:
            continue
        try:
            token = as_token(stem)
        except BadRow:
            continue
        if str(token) != stem:
            continue  # not the canonical lower-case form
        path = files.part_path(token)
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode):
            skipped += 1
            continue
        if info.st_mtime < cutoff:
            path.unlink(missing_ok=True)
            deleted += 1
    return deleted, skipped


def process_row(row_id: int, token: uuid.UUID, format_code: int, alias: str, root: Path) -> str:
    """One queue row in one transaction: lock it, delete the file, delete the row, commit.

    Returns ``PURGED``, ``GONE`` (file already absent) or ``ABSENT`` (row already removed).
    Raises ``BadRow`` (nothing deleted, row kept), or an ``OSError`` or ``DatabaseError`` (the
    transaction rolls back and the row stays for the next run).
    """
    with transaction.atomic(using=alias), connections[alias].cursor() as cursor:
        cursor.execute(_LOCK_ROW, [row_id])
        if cursor.fetchone() is None:
            return ABSENT
        deleted = remove_final(token, format_code, root)
        cursor.execute(_DELETE_ROW, [row_id])
    return PURGED if deleted else GONE


def run_purge(alias: str, now: datetime, report: Callable[[str], None]) -> PurgeResult:
    """Purge every due queue row, then sweep ``incoming/``. ``now`` is naive UTC.

    ``report`` gets one line per problem. Lines name the queue row ID or the kind of problem,
    never a path or a file name.
    """
    result = PurgeResult()
    root = real_root()
    last_id = 0
    while True:
        with connections[alias].cursor() as cursor:
            cursor.execute(_DUE, [now, last_id, BATCH])
            rows = cursor.fetchall()
        if not rows:
            break
        for row_id, raw_uuid, raw_code in rows:
            last_id = int(row_id)
            try:
                token = as_token(raw_uuid)
                outcome = process_row(last_id, token, int(raw_code), alias, root)
            except BadRow:
                result.bad += 1
                report(f"queue row {last_id} does not follow the path rules; it was kept")
                logger.warning("purge: a queue row was refused", extra={"queue_id": last_id})
                continue
            except (OSError, DatabaseError):
                result.errors += 1
                report(f"queue row {last_id} could not be purged; it was kept for the next run")
                logger.warning("purge: a queue row failed", extra={"queue_id": last_id})
                continue
            if outcome == PURGED:
                result.purged += 1
            elif outcome == GONE:
                result.already_gone += 1
    try:
        now_ts = now.replace(tzinfo=UTC).timestamp()
        result.staging_deleted, result.staging_skipped = sweep_incoming(now_ts, root)
    except BadRow:
        result.bad += 1
        report("the staging folder is not the expected folder under the root; nothing was swept")
    except OSError:
        result.errors += 1
        report("the staging folder could not be swept")
    return result
