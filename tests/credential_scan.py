"""The one scan of TC-061 ("no seeded account, no default credential"), standard library only.

TC-061 asks that no account exists in the repository, the migrations or the built image before
the first-Admin command has run, and that no default or fixed credential exists. The static test
(``test_security_static.py``) runs this scan over the source tree; the stack test runs the same
source text inside the built app image, so both apply the same patterns and the same exclusions.

What is NOT a seeded account or default credential, and is allowed (and nothing else is):

- ``ALLOWED_RUNTIME_CREATION``: two places create an account with ``User.objects.create(`` while
  the application or the operator runs, not at deploy time: the Admin's create-user view and the
  ``create_first_admin`` command. Each takes the account data from a form or the command line and
  gives it a temporary password made at that moment by ``generate_temp_password()`` (16 random
  characters, shown once, valid 24 hours) with ``must_change_password=True``. The scan checks
  both properties in the file, so a fixed password or a missing forced change fails it. Neither
  place runs on its own, so a fresh deployment holds no account from them.
"""

from __future__ import annotations

import re

DEFAULT_CREDENTIAL = re.compile(
    r"""(?ix)
    \b[\w.-]*(password|passwd|pwd|secret)[\w.-]*\s*[:=]\s*["'](?!\$|\{|<)[^"'\s][^"']{3,}["']
    | \badmin\s*[/:]\s*(admin|password)\b
    """
)
# Account rows or accounts made by a deploy-time mechanism: SQL inserts, the superuser commands,
# fixture loading.
SEEDED_DATA = re.compile(
    r"(?is)\binsert\s+(ignore\s+)?into\s+[`\w.]*user_account\b|createsuperuser|create_superuser"
    r"|\bloaddata\b"
)
# An account made through the ORM.
ORM_CREATE = re.compile(r"User\.objects\.(create|get_or_create|update_or_create)\(")

ALLOWED_RUNTIME_CREATION = {
    "usermgmt/views.py": (
        "the Admin's create-user view (API-023): temporary password, forced change"
    ),
    "opsmgmt/management/commands/create_first_admin.py": (
        "the operator's create_first_admin command (API-033): temporary password, forced change"
    ),
}


def problems(path: str, text: str) -> list[str]:
    """What is wrong with one file; ``path`` uses forward slashes (a suffix is enough)."""
    found: list[str] = []
    if DEFAULT_CREDENTIAL.search(text):
        found.append(f"{path}: a literal password or default login")
    if SEEDED_DATA.search(text):
        found.append(f"{path}: seeds an account (insert, superuser command or fixture)")
    if ORM_CREATE.search(text):
        reason = next(
            (why for suffix, why in ALLOWED_RUNTIME_CREATION.items() if path.endswith(suffix)), None
        )
        if "/migrations/" in path or reason is None:
            found.append(f"{path}: creates an account outside the two runtime places")
        elif "generate_temp_password(" not in text or "must_change_password=True" not in text:
            found.append(f"{path}: an account is created without a generated temporary password")
    return found
