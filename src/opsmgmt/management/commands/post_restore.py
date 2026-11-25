"""``manage.py post_restore [--skip-replay]`` (API-036, MOD-011, ADR-009, SEC-058, SEC-085).

Run by the operator inside the app container after the data is restored (the app is still closed:
the restore gate answers 503). In this order:

1. It prints the stored ``restore_reason`` as the first line (``unknown`` if the row is absent).
2. It deletes every session and clears the attachment purge queue (``tracker_ops`` is not
   restored, but a restored ``tracker`` may name attachments and accounts differently).
3. It prints every audit event and every ledger entry newer than the backup time, with the
   current role and state of each account and whether an audit entry matches (information only:
   the app account can insert audit rows, so the audit log is never proof). The backup time is
   the newest ``updated_at`` in the restored data, which is never later than the real backup time,
   so the list can only be longer than needed.
4. It lists what could be replayed (``opsmgmt.replay``: only events that take rights away, and
   ledger anonymisations, never a promotion or a re-enable).
5. With ``--skip-replay`` it stops here: nothing is applied, one audit entry says so, and the
   restore flag stays set until the operator runs ``post_restore`` again without the option.
6. Otherwise the operator types ``apply`` (apply the replayable items) or ``skip`` (apply none).
   Both end the review: the unapplied items are recorded in the audit log, ``ledger_review`` is
   set to ``reviewed``, ``max_updated_seen`` is reset to the restored maximum, and
   ``restore_state`` = ``clear`` and ``restore_reason`` = ``none`` are written together at the
   end, in one transaction with the replays. Anything else cancels (exit 1, the flag stays).

The audit trail: each applied item writes the audit entry of its own kind (``user_disable``,
``mfa_reset_operator``, ``role_change`` with the lower role, ``password_reset``,
``recovery_code_used``, ``anonymise``; actor ``operator``), each item that was not applied
writes ``restore_post`` with outcome ``refused`` and the account as target, and the run ends
with one ``restore_post`` entry with outcome ``success``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Final

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction

import audit
from accounts.models import User
from attachments.models import PurgeQueueEntry
from audit import viewer
from audit.models import AuditLog
from audit.writer import OPERATOR
from opsmgmt import replay, restore_detector, restore_state
from opsmgmt.models import OpsState
from privacy import ledger
from sessions_app.models import Session

APPLY: Final = "apply"
SKIP: Final = "skip"


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _newer(date: str, since: datetime | None) -> bool:
    """True if a ledger date is later than ``since``; a date that is not a time counts as newer."""
    if since is None:
        return True
    try:
        moment = datetime.fromisoformat(date)
    except ValueError:
        return True
    return moment.tzinfo is None or moment.astimezone(UTC) > since


class Command(BaseCommand):
    help = "After a restore: clear sessions and the purge queue, review and replay, open the app."
    # The system checks are for servers; an operator command reports its own errors.
    requires_system_checks: list[str] = []

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--skip-replay",
            action="store_true",
            help="apply nothing; print the list for manual review and leave the restore flag set",
        )

    def read_answer(self) -> str:
        """The operator's typed answer; end of input is a cancel."""
        try:
            return input().strip()
        except (EOFError, OSError):
            return ""

    def _account_text(self, accounts: dict[int, replay.Account], user_id: int | None) -> str:
        if user_id is None:
            return ""
        account = accounts.get(user_id)
        return f" [account {user_id}: {account.describe() if account else 'no such account'}]"

    def handle(self, *args: Any, **options: Any) -> None:
        skip_replay = bool(options["skip_replay"])
        out = self.stdout.write

        rows = restore_state.read_rows()
        reason = rows.get(restore_state.RESTORE_REASON)
        out(f"Restore reason: {reason if reason in restore_state.REASONS else 'unknown'}")

        with transaction.atomic():
            sessions, _ = Session.objects.all().delete()
            queued, _ = PurgeQueueEntry.objects.all().delete()
        out(f"Deleted {sessions} sessions and {queued} rows of the purge queue.")

        since = restore_detector.database_maximum()
        out(
            "Backup time (newest change in the restored data): "
            + (_iso(since) if since is not None else "none, the restored data is empty")
        )

        events = AuditLog.objects.order_by("occurred_at", "id")
        if since is not None:
            events = events.filter(occurred_at__gt=since)
        event_rows = list(
            events.values_list(
                "id",
                "occurred_at",
                "actor_type",
                "actor_user_id",
                "actor_address",
                "action",
                "target_type",
                "target_id",
                "outcome",
                "detail",
            )
        )
        try:
            ledger_lines = ledger.read_all()
        except (OSError, ValueError):
            raise CommandError(
                "The anonymisation ledger cannot be read. Fix it, then run post_restore again."
            ) from None

        wanted = {row[7] for row in event_rows if row[6] == "user" and row[7] is not None}
        wanted |= {user_id for user_id, _ in ledger_lines}
        accounts = {
            int(user.pk): replay.Account(user.role, user.is_enabled, user.anonymised)
            for user in User.objects.filter(pk__in=wanted)
        }

        out(f"Audit events newer than the backup: {len(event_rows)}")
        for (
            number,
            when,
            actor_type,
            actor_id,
            actor_address,
            action,
            t_type,
            t_id,
            outcome,
            detail,
        ) in event_rows:
            target_id = int(t_id) if t_type == "user" and t_id is not None else None
            out(
                f"  audit {number} {_iso(when)} "
                f"{viewer.actor_text(actor_type, actor_id, actor_address)} {action} "
                f"{viewer.target_text(t_type, t_id)} {outcome}"
                + (f" {detail}" if action == "role_change" and detail else "")
                + self._account_text(accounts, target_id)
            )

        listed = [
            (user_id, date)
            for user_id, date in ledger_lines
            if _newer(date, since) or not (accounts.get(user_id) and accounts[user_id].anonymised)
        ]
        out(f"Ledger entries newer than the backup or not matching the data: {len(listed)}")
        for user_id, date in listed:
            matching = AuditLog.objects.filter(
                action="anonymise", target_type="user", target_id=user_id
            ).exists()
            out(
                f"  ledger {date} account {user_id}"
                + self._account_text(accounts, user_id)
                + f" audit entry: {'yes' if matching else 'no audit entry'}"
            )

        items = replay.plan(
            ((row[0], row[5], row[8], row[6], row[7], row[9]) for row in event_rows),
            ledger_lines,
            accounts,
        )
        can_apply = sum(1 for item in items if item.replayable)
        out(f"Items for confirmation: {len(items)}, replayable: {can_apply}")
        for number, item in enumerate(items, start=1):
            out(f"  {number}. {item.text()}")

        if skip_replay:
            audit.record("restore_post", OPERATOR, outcome="refused")
            out(
                "--skip-replay: nothing was applied and the restore flag is still set. Review the "
                "list, act by hand if needed, then run post_restore again to clear the flag."
            )
            return

        out(
            f'Type "{APPLY}" to apply the {can_apply} replayable item(s), or "{SKIP}" to apply '
            "none. Either one ends the review and clears the restore flag. Anything else cancels:"
        )
        answer = self.read_answer()
        if answer not in (APPLY, SKIP):
            raise CommandError("Cancelled. Nothing more was changed; the restore flag is set.")

        applied = skipped = 0
        reset_needed: list[int] = []
        with transaction.atomic():
            for item in items:
                if answer == APPLY and item.replayable and replay.apply(item):
                    applied += 1
                    if item.kind == replay.PW_RESET:
                        reset_needed.append(item.user_id)
                else:
                    skipped += 1
                    audit.record(
                        "restore_post", OPERATOR, ("user", item.user_id), outcome="refused"
                    )
            newest = restore_detector.database_maximum()
            if newest is None:
                OpsState.objects.filter(name=restore_state.MAX_UPDATED_SEEN).delete()
            else:
                restore_state.set_value(
                    restore_state.MAX_UPDATED_SEEN, restore_detector.format_seen(newest)
                )
            ledger.mark_reviewed()
            restore_state.set_value(restore_state.RESTORE_REASON, restore_state.REASON_NONE)
            restore_state.set_value(restore_state.RESTORE_STATE, restore_state.CLEAR)
            audit.record("restore_post", OPERATOR)
        for user_id in reset_needed:
            out(
                f"Account {user_id}: the restored password is refused. The account needs an "
                "Admin password reset before it can sign in (CD-20)."
            )
        out(f"Applied {applied} item(s), skipped {skipped}. The restore flag is cleared.")
