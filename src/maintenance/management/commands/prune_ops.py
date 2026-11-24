"""``manage.py prune_ops`` (API-039, MOD-013, SEC-005, SEC-013, SEC-016, SEC-017, SEC-045).

Deletes, as the account ``maint`` on ``tracker_ops``:

- sessions whose ``expire_date`` has passed (DAT-008; the rate counters live in the session row);
- pending logins past ``expires_at`` (DAT-009);
- ``login_failure`` rows older than 24 hours (DAT-010) and ``login_throttle`` rows whose
  ``blocked_until`` is more than 24 hours past (DAT-011);
- ``action_token`` rows past ``expires_at`` (DAT-014);
- ``upload_attempt`` rows older than one hour (DAT-015).

The account has SELECT and DELETE only, so it can never write a token, a counter or an attempt.
It does not touch ``ops_state`` (the restore flag), which no rule here names.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Final

from django.core.management.base import BaseCommand

from maintenance.jobs import delete_in_batches, job_lock, ops_alias, utc_now

LOCK_NAME: Final = "tracker.maintenance.prune_ops"
DAY: Final = timedelta(hours=24)
HOUR: Final = timedelta(hours=1)

# (label, statement, age of the row before it goes). One fixed statement per table.
RULES: Final = (
    (
        "sessions",
        "DELETE FROM `tracker_ops`.`session` WHERE expire_date < %s LIMIT %s",
        timedelta(0),
    ),
    (
        "pending logins",
        "DELETE FROM `tracker_ops`.`pending_login` WHERE expires_at < %s LIMIT %s",
        timedelta(0),
    ),
    (
        "login failures",
        "DELETE FROM `tracker_ops`.`login_failure` WHERE failed_at < %s LIMIT %s",
        DAY,
    ),
    (
        "login throttles",
        "DELETE FROM `tracker_ops`.`login_throttle` WHERE blocked_until < %s LIMIT %s",
        DAY,
    ),
    (
        "action tokens",
        "DELETE FROM `tracker_ops`.`action_token` WHERE expires_at < %s LIMIT %s",
        timedelta(0),
    ),
    (
        "upload attempts",
        "DELETE FROM `tracker_ops`.`upload_attempt` WHERE attempted_at < %s LIMIT %s",
        HOUR,
    ),
)


class Command(BaseCommand):
    help = "Delete expired sessions, tokens, pending logins, failure and attempt rows."
    requires_system_checks: list[str] = []

    def handle(self, *args: Any, **options: Any) -> None:
        now = utc_now()
        alias = ops_alias()
        with job_lock(alias, LOCK_NAME) as held:
            if not held:
                self.stdout.write("Another run of prune_ops is working; nothing was done.")
                return
            for label, statement, age in RULES:
                deleted = delete_in_batches(alias, statement, now - age)
                self.stdout.write(f"Deleted {deleted} {label}.")
