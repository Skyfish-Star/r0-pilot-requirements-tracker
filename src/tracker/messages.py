"""Texts of the ``msg.*`` keys of ``ux-design.md`` that the screens show (MOD-001, MOD-004).

The key selects the text; no text ever takes a value from the request (SEC-031). Error-page texts
and the 409 table stay in ``tracker.errors``. Texts marked "fixed" in the UX design may not change
without the requirement that fixes them (``msg.pw_check_down``).
"""

from __future__ import annotations

from typing import Final

TEXT: Final = {
    "msg.login_failed": "Login failed. Check your login name and password and try again.",
    "msg.login_timeout": "The login took too long. Log in again.",
    "msg.too_many": "Too many requests. Wait a moment and try again.",
    "msg.session_expired": (
        "Your session has expired. Log in again. Changes you had not saved were not stored."
    ),
    "msg.logged_out": "You have been logged out.",
    "msg.others_ended": "Your other sessions have been logged out.",
    "msg.must_change": "You must set a new password before you continue.",
    "msg.must_enrol": "Admin accounts must set up an authenticator app before you continue.",
    "msg.pw_length": "The new password must be 12 to 128 characters long.",
    "msg.pw_breached": (
        "This password appears in a list of leaked passwords. Choose a different password."
    ),
    "msg.pw_check_down": "The password check is unavailable, try again later",
    "msg.pw_mismatch": "The two new passwords do not match.",
    "msg.pw_current_wrong": "The current password is not correct.",
    "msg.pw_changed": "Your password has been changed.",
    "msg.code_failed": "The code was not accepted. Try again.",
    "msg.enrol_code_wrong": "The code is not correct. Check your authenticator app and try again.",
    "msg.already_enrolled": "An authenticator app is already set up for your account.",
    "msg.recovery_once": (
        "Save these recovery codes now. They are shown only once and each works once."
    ),
    # Admin screens (MOD-005, INC-05). `msg.login_used` is fixed by REQ-065.
    "msg.login_used": "Login name already in use.",
    "msg.loginname_invalid": (
        "Login name must be 3 to 64 characters: letters, digits, dot, underscore or hyphen."
    ),
    "msg.displayname_invalid": (
        "Display name must be 1 to 100 characters with no control characters."
    ),
    "msg.role_invalid": "Choose a role: Reporter, Triager or Admin.",
    "msg.temp_once": (
        "This temporary password is shown only once. Copy it now and do not reload this page. "
        "It stops working 24 hours after it was created."
    ),
    "msg.user_updated": "The account has been updated.",
    # Audit log (INC-12). `msg.audit_empty` is fixed by REQ-067.
    "msg.audit_empty": "No audit entries.",
    "msg.last_admin": (
        "This would leave no enabled Admin. At least one enabled Admin is required."
    ),
    # Confirmation actions (INC-06).
    "msg.confirm_tick": 'Tick "I confirm" to anonymise this account.',
    "msg.enable_anonymised": "An anonymised account cannot be enabled again.",
    "msg.anon_refused": "Only a disabled account that is not yet anonymised can be anonymised.",
    # Items (MOD-006, INC-07). `msg.list_empty`, `msg.filter_empty` and `msg.no_assignee` /
    # `msg.no_attachments` are fixed by REQ-054, REQ-055 and REQ-056, `msg.assignee_disabled` by
    # REQ-059 and REQ-044. Texts with a placeholder are filled by `fill()` from values the server
    # chose (field labels, an error ID), never from the request.
    "msg.list_empty": "No items yet.",
    "msg.filter_empty": "No items match this filter.",
    "msg.no_assignee": "No assignee",
    "msg.no_attachments": "No attachments",
    "msg.assignee_disabled": "{name} (disabled)",
    "msg.read_only": "You can view this item but not change it.",
    "msg.field_required": "{field} is required.",
    "msg.field_too_long": "{field} must be at most {n} characters.",
    "msg.bug_only": "Bug details apply to type Bug only. Clear {fields} or change the type.",
    "msg.save_failed": (
        "The item could not be saved because of a server error. Your input is still in the "
        "form. Try again. Error ID: {id}"
    ),
    "msg.item_created": "Item captured.",
    "msg.item_saved": "Item saved.",
    # Item actions (INC-08). `msg.status_changed` is the notice of a redirect and takes no value;
    # the fragment text names the status the server saved, never a request value (design, notice
    # table). `msg.rank_moved` is the position text of the priority fragment (API-014).
    "msg.status_changed": "Status changed.",
    "msg.status_changed_to": "Status changed to {status}.",
    "msg.transition_refused": "That status change is not allowed.",
    "msg.assignee_invalid": "Choose an enabled user as assignee.",
    "msg.rank_moved": "Moved to position {n} of {m} in {priority}.",
    "msg.rank_edge": "Already at the {edge} of {priority}.",
    "msg.rank_failed": "The order could not be changed. The list shows the current order.",
    # Attachments (MOD-007, INC-10). `msg.upload_type` is fixed by REQ-032, `msg.upload_down` by the
    # software design (error handling); the others are the proposed texts of the UX design.
    "msg.upload_type": "File type not allowed. Allowed types: PNG, JPEG, WebP, GIF.",
    "msg.upload_count": "An item can have at most 5 attachments.",
    "msg.upload_size": "The file is larger than 10 MB (10,000,000 bytes).",
    "msg.upload_quota": "Uploads are not possible right now. Ask an Admin.",
    "msg.upload_down": "Upload temporarily unavailable",
    "msg.attachment_uploaded": "Attachment uploaded.",
    # INC-11. The text of the redirect notice and of the panel fragment is the same (DC-006).
    "msg.attachment_removed": "Attachment removed.",
    # Admin status screen (INC-13, SCR-015, UC-028). `{local_time}` and `{utc_time}` are filled by
    # the template around a `<time>` element (``opsmgmt.banner``), never from the request. The
    # two `none recorded` texts are the second form of `msg.restore_last` and `msg.detect_last`.
    "msg.backup_warning": (
        "Warning: the last successful backup was on {local_time} (UTC {utc_time})."
    ),
    "msg.backup_none": "Warning: no successful backup has been recorded.",
    "msg.restore_last": "Last restore: {local_time} (UTC {utc_time})",
    "msg.restore_last_none": "Last restore: none recorded",
    "msg.detect_last": "Last automatic detection: {local_time} (UTC {utc_time})",
    "msg.detect_last_none": "Last automatic detection: none recorded",
}


def fill(key: str, **values: object) -> str:
    """The text of a message key with its placeholders filled by server-chosen values."""
    return TEXT[key].format(**values)


def text_for(key: str | None) -> str | None:
    """Return the fixed text of a message key, or None for an unknown key."""
    return TEXT.get(key) if key is not None else None
