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

# CD-12: the one exception to "field names only". The `detail` of `role_change` carries the new
# role as one of these three fixed names (an enumeration, not personal data), so `post_restore`
# can tell a demotion from a promotion. They match the pattern of `ck_audit_detail` (lower case and
# underscore only), so the table needs no change. They are valid for `role_change` and for nothing
# else, and `role_change` must carry exactly one of them.
ROLE_DETAILS: Final = {
    "Reporter": "role_reporter",
    "Triager": "role_triager",
    "Admin": "role_admin",
}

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
        *ROLE_DETAILS.values(),
    }
)
