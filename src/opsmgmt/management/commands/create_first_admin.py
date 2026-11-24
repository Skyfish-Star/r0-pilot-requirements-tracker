"""``manage.py create_first_admin`` (API-033, MOD-011, REQ-068, REQ-069, SEC-078, SEC-079).

Run by the operator inside the app container. Creates one enabled Admin with a generated
temporary password, prints that password once, and writes the audit entry ``first_admin_create``
with the actor ``operator`` in the same transaction. The password is never stored in readable
form, never logged and never an argument. At the first login the Admin must change it and then
enrol an authenticator app (REQ-040, REQ-049).

Exit 0 on success. Exit 1, with nothing created, if an enabled Admin already exists, if the login
name or display name is invalid (REQ-066), or if the login name is taken.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Final

from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction
from django.utils import timezone

import audit
from accounts.models import User
from accounts.passwords import generate_temp_password
from accounts.slots import SlotsBusy
from audit.writer import OPERATOR
from opsmgmt.waiting import hash_when_free
from usermgmt.forms import UserCreateForm

TEMP_PASSWORD_LIFETIME: Final = timedelta(hours=24)
DEFAULT_LOGIN_NAME: Final = "admin"
DEFAULT_DISPLAY_NAME: Final = "Administrator"


def _enabled_admin_exists() -> bool:
    return bool(User.objects.filter(role="Admin", is_enabled=True).exists())


class Command(BaseCommand):
    help = "Create the first Admin account and print its temporary password once."
    # The system checks are for servers; an operator command reports its own errors.
    requires_system_checks: list[str] = []

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--login-name", default=DEFAULT_LOGIN_NAME)
        parser.add_argument("--display-name", default=DEFAULT_DISPLAY_NAME)

    def handle(self, *args: Any, **options: Any) -> None:
        if _enabled_admin_exists():
            raise CommandError("An enabled Admin already exists. Nothing was created.")
        form = UserCreateForm(
            {
                "login_name": options["login_name"],
                "display_name": options["display_name"],
                "role": "Admin",
            }
        )
        if not form.is_valid():
            fields = ", ".join(sorted(name.replace("_", " ") for name in form.errors))
            raise CommandError(f"Invalid {fields}. Nothing was created.")
        data = form.cleaned_data
        if User.objects.filter(login_name=data["login_name"]).exists():
            raise CommandError("That login name is already in use. Nothing was created.")

        temporary = generate_temp_password()
        try:
            password_hash = hash_when_free(temporary)
        except SlotsBusy:
            raise CommandError("No password hashing slot became free. Try again.") from None
        try:
            with transaction.atomic():
                if _enabled_admin_exists():  # a second run that finished first
                    raise CommandError("An enabled Admin already exists. Nothing was created.")
                created = User.objects.create(
                    login_name=data["login_name"],
                    display_name=data["display_name"],
                    role="Admin",
                    is_enabled=True,
                    must_change_password=True,
                    temp_password_expires_at=timezone.now() + TEMP_PASSWORD_LIFETIME,
                    password=password_hash,
                )
                audit.record("first_admin_create", OPERATOR, ("user", int(created.pk)))
        except IntegrityError:
            raise CommandError("That login name is already in use. Nothing was created.") from None

        # The only output of the temporary password: this console, once.
        self.stdout.write(f"Admin account created. Login name: {created.login_name}")
        self.stdout.write(f"Temporary password (shown once, valid 24 hours): {temporary}")
        self.stdout.write(
            "At the first login the password must be changed, then an authenticator app set up."
        )
