"""Fixed audit vocabularies (DAT-007, SEC-046, SEC-099). No Django import, so any module can use it.

A new action code needs a migration of ``ck_audit_action``; that is intended.
"""

from __future__ import annotations

from typing import Final

ACTION_CODES: Final = (
    "login_success",
    "recovery_code_used",
    "login_failure",
    "account_lock",
    "throttle",
    "password_change",
    "mfa_enrol",
    "sessions_end_others",
    "user_create",
    "role_change",
    "user_disable",
    "user_enable",
    "account_unlock",
    "password_reset",
    "mfa_reset",
    "anonymise",
    "item_create",
    "item_edit",
    "status_change",
    "priority_change",
    "rank_change",
    "assignee_change",
    "access_denied",
    "attachment_upload",
    "attachment_remove",
    "first_admin_create",
    "mfa_reset_operator",
    "restore_begin",
    "restore_post",
    "restore_detected",
    "totp_key_rotate",
)

ACTOR_TYPES: Final = ("user", "address", "operator", "system")
TARGET_TYPES: Final = ("user", "item", "attachment")
OUTCOMES: Final = ("success", "refused")

# The one place a client address may be stored (ADR-010, SEC-047, SEC-067): failed logins and
# throttle episodes. ``ck_audit_address_only`` enforces the same rule in the database.
ADDRESS_ACTIONS: Final = frozenset({"login_failure", "throttle"})

# Names the `detail` column may hold: the content fields of an item whose change is recorded
# (SEC-099, DAT-004), `recovery` for a login with a recovery code (MOD-004), and `status`,
# `priority`, `assignee` and `rank` for the item actions of API-013 to API-015. Never a value.
DETAIL_NAMES: Final = frozenset(
    {
        "title",
        "description",
        "type",
        "bug_steps",
        "bug_expected",
        "bug_actual",
        "recovery",
        "status",
        "priority",
        "assignee",
        "rank",
    }
)
