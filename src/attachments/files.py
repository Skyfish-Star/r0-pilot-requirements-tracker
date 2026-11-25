"""The attachment volume: staging files and final paths (MOD-007, SEC-039, DC-018).

Every path is built here from a generated ``uuid4`` and a format code of the allowlist, never from
anything the client sent. Staging files are ``incoming/<uuid4>.part``. A final file
``<aa>/<uuid4>.<ext>`` (``aa`` the first two hex characters) is created only by the ``on_commit``
rename of a committed row, so no final-path file exists for a row that was never committed.
"""

from __future__ import annotations

import contextlib
import logging
import os
import uuid
from pathlib import Path
from typing import Final

from django.conf import settings

from imgworker import protocol

logger = logging.getLogger("tracker.attachments")

EXTENSIONS: Final = {
    protocol.FORMAT_PNG: "png",
    protocol.FORMAT_JPEG: "jpg",
    protocol.FORMAT_WEBP: "webp",
    protocol.FORMAT_GIF: "gif",
}
INCOMING: Final = "incoming"


def attachment_root() -> Path:
    return Path(settings.TRACKER_ATTACHMENT_ROOT)


def part_path(token: uuid.UUID) -> Path:
    return attachment_root() / INCOMING / f"{token}.part"


def final_path(token: uuid.UUID, format_code: int) -> Path:
    name = str(token)
    return attachment_root() / name[:2] / f"{name}.{EXTENSIONS[format_code]}"


def write_part(token: uuid.UUID, data: bytes) -> Path:
    """Write ``data`` to the staging file of ``token`` and ``fsync`` it; remove it on failure."""
    path = part_path(token)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    # Owner read-write, group read: the backup job reads the volume through the attachment group
    # (ADR-005, ADR-011, SEC-055); nobody else can read it.
    fd = os.open(path, flags, 0o640)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        discard(path)
        raise
    return path


def discard(path: Path) -> None:
    """Delete a staging file; a failure is logged and never raised over the real error."""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.error("a staging file could not be deleted")


def move_into_place(part: Path, final: Path) -> None:
    """Rename the staging file to its final path (atomic on one volume)."""
    with contextlib.suppress(FileExistsError):
        final.parent.mkdir()
        # Owner and group may read, write and search (setgid keeps the attachment group): the
        # maintenance job deletes purged files and the backup job reads them through the group
        # (ADR-005, ADR-011). An explicit chmod, because the process umask would remove the bits.
        final.parent.chmod(0o2770)
    os.replace(part, final)
