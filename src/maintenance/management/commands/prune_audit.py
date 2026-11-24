"""``manage.py prune_audit`` (API-038, MOD-013, SEC-050, SEC-069, SEC-099).

Deletes audit entries older than 365 days, item-change entries included (SD-01), as the account
``audit_retention``, the only account that can delete from ``tracker_audit``. Prints the count; the
count goes to the job log and not to the audit table (the account only deletes).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Final

from django.core.management.base import BaseCommand

from maintenance.jobs import audit_alias, delete_in_batches, job_lock, utc_now

RETENTION: Final = timedelta(days=365)
LOCK_NAME: Final = "tracker.maintenance.prune_audit"
_DELETE: Final = "DELETE FROM `tracker_audit`.`audit_log` WHERE occurred_at < %s LIMIT %s"


class Command(BaseCommand):
    help = "Delete audit entries older than 365 days."
    # The maintenance settings hold no SECRET_KEY, which the system checks would read.
    requires_system_checks: list[str] = []

    def handle(self, *args: Any, **options: Any) -> None:
        cutoff = utc_now() - RETENTION
        alias = audit_alias()
        with job_lock(alias, LOCK_NAME) as held:
            if not held:
                self.stdout.write("Another run of prune_audit is working; nothing was done.")
                return
            deleted = delete_in_batches(alias, _DELETE, cutoff)
        self.stdout.write(f"Deleted {deleted} audit entries older than 365 days.")
