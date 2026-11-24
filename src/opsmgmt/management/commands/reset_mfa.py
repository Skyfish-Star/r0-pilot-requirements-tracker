"""``manage.py reset_mfa LOGIN`` (API-034, MOD-011, SEC-012, SEC-064, SEC-080).

Run by the operator inside the app container, for an Admin who lost the authenticator and every
recovery code. Deletes the TOTP secret, the pending secret and the recovery codes of the account
and all its sessions, and writes the audit entry ``mfa_reset_operator`` (actor ``operator``,
target the internal ID) in the same transaction. There is no HTTP route for it.

Exit 0 on success; exit 1 and nothing changed if no account has that login name. The output names
the internal ID, never the login name, and holds no secret.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import User
from accounts.services import reset_mfa
from audit.writer import OPERATOR


class Command(BaseCommand):
    help = "Remove the authenticator and recovery codes of an account and end its sessions."
    # The system checks are for servers; an operator command reports its own errors.
    requires_system_checks: list[str] = []

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("login", help="login name of an existing account")

    def handle(self, *args: Any, **options: Any) -> None:
        target = User.objects.filter(login_name=options["login"]).first()
        if target is None:
            raise CommandError("No account has that login name. Nothing was changed.")
        with transaction.atomic():
            reset_mfa(target, OPERATOR)
        self.stdout.write(
            f"MFA of account {target.pk} was reset and its sessions were ended. "
            "It must set up an authenticator app again at the next login."
        )
