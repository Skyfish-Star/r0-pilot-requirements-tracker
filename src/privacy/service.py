"""``anonymise(user, actor)`` (MOD-010, REQ-043, REQ-044, SEC-060, SEC-061).

One transaction (the caller's request transaction): the display name and the login name become
"Anonymised user N" (N is the internal ID, so it is unique and carries nothing personal), the
password hash, TOTP secrets, recovery codes, pending logins and sessions are deleted, the role and
the disabled flag stay, the flag ``anonymised`` is set and one audit entry names the internal ID.
After the commit one ledger line is appended (``transaction.on_commit``). A failure to write that
line is logged and never raised: the account is anonymised already, and the start-up
reconciliation (``ledger.reconcile_on_start``) appends a line that is missing (SEC-093).

Items keep their reporter and assignee keys, so they now show the placeholder (REQ-044).
"""

from __future__ import annotations

import logging
from typing import Any

from django.db import transaction

import audit
from accounts.models import PendingLogin, RecoveryCode, User
from privacy import ledger
from sessions_app.service import revoke_all

logger = logging.getLogger("tracker.privacy")


def _append_to_ledger(user_id: int) -> None:
    try:
        ledger.append(user_id)
    except OSError:
        logger.error("anonymisation ledger line could not be written", extra={"user_id": user_id})


def anonymise(user: User, actor: Any, *, append_to_ledger: bool = True) -> None:
    """Anonymise a disabled account that is not yet anonymised; raise ``ValueError`` otherwise.

    ``post_restore`` passes ``append_to_ledger=False`` when it applies a line that the ledger
    already holds, so the ledger does not get a second line for the same account.
    """
    if user.anonymised or user.is_enabled:
        raise ValueError("only a disabled account that is not anonymised can be anonymised")
    user_id = int(user.pk)
    placeholder = f"Anonymised user {user_id}"
    User.objects.filter(pk=user_id).update(
        login_name=placeholder,
        display_name=placeholder,
        password=None,
        totp_secret_enc=None,
        totp_pending_enc=None,
        last_totp_step=None,
        must_change_password=False,
        temp_password_expires_at=None,
        anonymised=True,
        is_enabled=False,
    )
    RecoveryCode.objects.filter(user_id=user_id).delete()
    PendingLogin.objects.filter(user_id=user_id).delete()
    revoke_all(user)
    audit.record("anonymise", actor, ("user", user_id))
    if append_to_ledger:
        transaction.on_commit(lambda: _append_to_ledger(user_id))
