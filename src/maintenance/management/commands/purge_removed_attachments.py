"""``manage.py purge_removed_attachments`` (API-040, MOD-013, SEC-062, SEC-095, DC-002).

Deletes the files of removed attachments 48 hours after they were queued, and the staging files
``incoming/<uuid4>.part`` older than one hour, as the account ``maint`` (SELECT and DELETE on
``tracker_ops`` only). The rules are in ``maintenance.purge``. Exit code 0 when every due row was
handled; exit code 1, after all other rows were handled, when a row was bad (reported and kept) or
a file or database error kept a row for the next run. A second run that starts while one is
working does nothing and exits 0.
"""

from __future__ import annotations

from typing import Any, Final

from django.core.management.base import BaseCommand, CommandError

from maintenance.jobs import job_lock, ops_alias, utc_now
from maintenance.purge import run_purge

LOCK_NAME: Final = "tracker.maintenance.purge_removed_attachments"


class Command(BaseCommand):
    help = "Delete the files of removed attachments (after 48 hours) and stale staging files."
    requires_system_checks: list[str] = []

    def handle(self, *args: Any, **options: Any) -> None:
        alias = ops_alias()
        with job_lock(alias, LOCK_NAME) as held:
            if not held:
                self.stdout.write(
                    "Another run of purge_removed_attachments is working; nothing was done."
                )
                return
            try:
                result = run_purge(alias, utc_now(), lambda line: self.stderr.write(line))
            except OSError:
                raise CommandError(
                    "The attachment root could not be read; nothing was deleted."
                ) from None
        self.stdout.write(
            f"Purged {result.purged} attachment files, {result.already_gone} already gone, "
            f"{result.staging_deleted} staging files; {result.bad} bad rows, "
            f"{result.errors} errors."
        )
        if result.bad or result.errors:
            raise CommandError("Some rows were kept; see the lines above.")
