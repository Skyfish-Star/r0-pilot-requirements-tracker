"""``manage.py purge_proxy_logs`` (API-041, MOD-013, SEC-071, SEC-095).

Deletes rolled proxy log files older than 30 days from the volume ``proxy_logs`` by name pattern,
never the active file. It needs no database.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from maintenance.proxy_logs import purge_rolled_logs


class Command(BaseCommand):
    help = "Delete rolled proxy access logs older than 30 days."
    requires_system_checks: list[str] = []

    def handle(self, *args: Any, **options: Any) -> None:
        directory = Path(settings.TRACKER_PROXY_LOG_DIR)
        try:
            deleted, skipped = purge_rolled_logs(directory, timezone.now().timestamp())
        except OSError:
            raise CommandError(
                "The proxy log folder could not be read; nothing was deleted."
            ) from None
        self.stdout.write(f"Deleted {deleted} rolled proxy log files older than 30 days.")
        if skipped:
            self.stdout.write(f"Skipped {skipped} names that are not regular files.")
