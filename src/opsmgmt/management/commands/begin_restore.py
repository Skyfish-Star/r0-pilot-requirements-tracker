"""``manage.py begin_restore`` (API-035, MOD-011, SEC-085, NFR-006).

Run by the operator inside the app container before a restore, while the app is still up. Sets
``restore_state`` = ``pending`` and ``restore_reason`` = ``manual`` in ``tracker_ops.ops_state``
(not backed up and not restored, so the flag survives the restore) and writes the audit entry
``restore_begin`` with the actor ``operator``, in one transaction. From then on the restore gate
answers 503 on every route except ``/healthz``. Only ``post_restore`` clears the flag.

Exit 0 on success. The output names the reason and holds no secret.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand
from django.db import transaction

import audit
from audit.writer import OPERATOR
from opsmgmt import restore_state


class Command(BaseCommand):
    help = "Close the app (503 on every route except /healthz) before a restore."
    # The system checks are for servers; an operator command reports its own errors.
    requires_system_checks: list[str] = []

    def handle(self, *args: Any, **options: Any) -> None:
        with transaction.atomic():
            restore_state.set_pending(restore_state.REASON_MANUAL)
            audit.record("restore_begin", OPERATOR)
        self.stdout.write(
            f"Restore pending (reason {restore_state.REASON_MANUAL}). The app now answers 503 "
            "on every route except /healthz. Run post_restore after the data is restored."
        )
