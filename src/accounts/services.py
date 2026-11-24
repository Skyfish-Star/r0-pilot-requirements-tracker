"""Account operations shared by the Admin screens and the operator commands (MOD-004).

``reset_mfa`` is called by API-028 (actor: the Admin) and, from INC-12, by the operator command
``reset_mfa`` (actor: the word ``operator``). It runs in the caller's transaction, so the change
and its audit entry commit or roll back together.
"""

from __future__ import annotations

from typing import Any

import audit
from accounts.models import PendingLogin, RecoveryCode, User
from audit.writer import OPERATOR
from sessions_app.service import revoke_all


def reset_mfa(user: User, actor: Any) -> None:
    """Remove the TOTP secret, the pending secret and every recovery code, and end all sessions.

    The next login offers enrolment, and an Admin must enrol before anything else (REQ-049).
    Pending-login records are deleted too, so a half-finished login cannot reach the code step.
    """
    User.objects.filter(pk=user.pk).update(
        totp_secret_enc=None, totp_pending_enc=None, last_totp_step=None
    )
    RecoveryCode.objects.filter(user_id=user.pk).delete()
    PendingLogin.objects.filter(user_id=user.pk).delete()
    revoke_all(user)
    action = "mfa_reset_operator" if actor == OPERATOR else "mfa_reset"
    audit.record(action, actor, ("user", int(user.pk)))
