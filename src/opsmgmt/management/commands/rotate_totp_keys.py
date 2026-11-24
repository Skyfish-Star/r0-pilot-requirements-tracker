"""``manage.py rotate_totp_keys`` (API-037, MOD-011, SEC-052, ADR-007).

Run by the operator after the new primary key is in the secrets and the previous key is still
configured as ``APP_ENCRYPTION_KEY_PREVIOUS_FILE``. Re-encrypts every stored TOTP secret and
pending secret that does not yet use the primary key, then writes the audit entry
``totp_key_rotate`` (actor ``operator``), all in one transaction:

1. Every account row that holds a secret is locked (``SELECT ... FOR UPDATE``).
2. Every token is opened with the configured keys first; if one cannot be opened the command
   stops with exit 1 before any write (so a wrong key file never destroys a secret).
3. Each new token is checked to open under the primary key alone with the same plain text.
4. The new tokens are written, read back and checked again, and the audit row is inserted.

Any failure rolls the whole transaction back, so a failure leaves every secret as it was, and
the previous key still opens them: no secret is mixed or lost. A second run finds nothing left to
change, which tells the operator that the previous key can be removed. Nothing secret is printed.
Exit 0 on success; exit 1 on any failure.
"""

from __future__ import annotations

from typing import Any, Final

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

import audit
from accounts.models import User
from audit.writer import OPERATOR
from opsmgmt.rotation import reencrypt

COLUMNS: Final = ("totp_secret_enc", "totp_pending_enc")


class Command(BaseCommand):
    help = "Re-encrypt every stored TOTP secret under the new primary key."
    # The system checks are for servers; an operator command reports its own errors.
    requires_system_checks: list[str] = []

    def handle(self, *args: Any, **options: Any) -> None:
        keys = tuple(settings.TRACKER_ENCRYPTION_KEYS)
        if not keys:
            raise CommandError("No encryption key is configured. Nothing was changed.")
        unchanged = 0
        with transaction.atomic():
            accounts = list(
                User.objects.select_for_update()
                .filter(Q(totp_secret_enc__isnull=False) | Q(totp_pending_enc__isnull=False))
                .order_by("pk")
            )
            writes: list[tuple[int, str, bytes]] = []
            for account in accounts:
                for column in COLUMNS:
                    stored = getattr(account, column)
                    if stored is None:
                        continue
                    try:
                        fresh = reencrypt(bytes(stored), keys)
                    except InvalidToken:
                        raise CommandError(
                            f"A stored secret of account {account.pk} cannot be opened with the "
                            "configured keys. Nothing was changed."
                        ) from None
                    if fresh is None:
                        unchanged += 1
                    else:
                        writes.append((int(account.pk), column, fresh))
            for pk, column, fresh in writes:
                User.objects.filter(pk=pk).update(**{column: fresh})
            primary = Fernet(keys[0])
            for pk, column, _ in writes:
                stored_now = User.objects.values_list(column, flat=True).get(pk=pk)
                try:
                    primary.decrypt(bytes(stored_now))
                except (InvalidToken, TypeError):
                    raise CommandError(
                        f"The new secret of account {pk} did not read back. Nothing was changed."
                    ) from None
            audit.record("totp_key_rotate", OPERATOR)
        self.stdout.write(
            f"Re-encrypted {len(writes)} secrets under the primary key; "
            f"{unchanged} already used it. Run the command again: when it re-encrypts 0 "
            "secrets, the previous key can be removed."
        )
