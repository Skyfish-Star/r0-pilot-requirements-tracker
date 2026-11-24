"""Deletion of rolled proxy access logs (API-041, MOD-013, SEC-071, SEC-095, TM-027).

Caddy rolls its access log by size and keeps files for 720 hours itself (ADR-008); this job also
deletes rolled files older than 30 days each day. It accepts only the exact name pattern of a
rolled file, ``access-<UTC time>.log`` or ``access-<UTC time>.log.gz`` (the roll format of
Caddy's log library), so the active file ``access.log``, any other file and any folder are never
touched. A link is skipped, never followed. The age is the file's last-modified time, which for a
rolled file is the moment it was rolled.
"""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from typing import Final

MAX_AGE_SECONDS: Final = 30 * 24 * 3600
ROLLED_NAME: Final = re.compile(
    r"\Aaccess-[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}-[0-9]{2}-[0-9]{2}\.[0-9]{3}\.log(\.gz)?\Z"
)


def purge_rolled_logs(directory: Path, now_ts: float) -> tuple[int, int]:
    """Delete rolled files older than 30 days; return ``(deleted, skipped)``.

    ``skipped`` counts names of the rolled pattern that are not regular files (a link or a
    folder). ``OSError`` if the directory is missing (the volume is not mounted).
    """
    cutoff = now_ts - MAX_AGE_SECONDS
    with os.scandir(directory) as entries:
        names = sorted(entry.name for entry in entries)
    deleted = skipped = 0
    for name in names:
        if not ROLLED_NAME.fullmatch(name):
            continue
        path = directory / name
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
