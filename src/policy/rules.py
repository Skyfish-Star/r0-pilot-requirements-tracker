"""Authorisation rules: the only place that decides rights (MOD-002, ADR-004).

``can()`` is pure: it reads attributes of the objects it is given and touches no database, no
request and no clock. The status-transition table is copied from ``requirements.md`` (section
"Status transitions", REQ-019 to REQ-025) and the edit and attachment rights from REQ-026 to
REQ-028 and the attachment rights table (UD-10). Anything not listed is refused (fail closed).

Duck typing: a user has ``pk``, ``role``, ``is_authenticated`` and optionally ``is_enabled``;
an item has ``status``, ``reporter_id`` and ``assignee_id``; an attachment has
``uploaded_by_id``.
"""

from __future__ import annotations

from typing import Any, Final

REPORTER: Final = "Reporter"
TRIAGER: Final = "Triager"
ADMIN: Final = "Admin"
ROLES: Final = frozenset({REPORTER, TRIAGER, ADMIN})
STAFF_ROLES: Final = frozenset({TRIAGER, ADMIN})

NEW: Final = "New"
IN_PROGRESS: Final = "In progress"
READY_FOR_TESTING: Final = "Ready for testing"
COMPLETED: Final = "Completed"
STATUSES: Final = (NEW, IN_PROGRESS, READY_FOR_TESTING, COMPLETED)

ACTIONS: Final = frozenset(
    {
        "capture",
        "view_items",
        "edit_fields",
        "set_priority",
        "set_rank",
        "set_assignee",
        "move_status",
        "upload",
        "remove_attachment",
        "view_attachment",
        "manage_users",
        "read_audit",
        "change_own_password",
        "end_other_sessions",
        "enrol_mfa",
    }
)

# Marker in the transition table for "the assignee of that item" (REQ-021).
ASSIGNEE: Final = "assignee"

# {(from, to): roles}. Every pair that is not a key is refused for everybody (REQ-025).
TRANSITIONS: Final[dict[tuple[str, str], frozenset[str]]] = {
    (NEW, IN_PROGRESS): frozenset({TRIAGER, ADMIN}),
    (IN_PROGRESS, READY_FOR_TESTING): frozenset({TRIAGER, ADMIN, ASSIGNEE}),
    (READY_FOR_TESTING, COMPLETED): frozenset({TRIAGER, ADMIN}),
    (READY_FOR_TESTING, IN_PROGRESS): frozenset({TRIAGER, ADMIN}),
    (COMPLETED, NEW): frozenset({TRIAGER, ADMIN}),
}

# Edit-rights table for fields (REQ-026 to REQ-028, SEC-025, SEC-026).
FULL_EDIT_FIELDS: Final = frozenset(
    {"title", "description", "type", "bug_steps", "bug_expected", "bug_actual"}
)
ASSIGNEE_EDIT_FIELDS: Final = frozenset({"description", "bug_steps", "bug_expected", "bug_actual"})


def _is_active(user: Any) -> bool:
    """A signed-in, enabled user with a known role; anything else has no rights."""
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_enabled", True) is False:
        return False
    return getattr(user, "role", None) in ROLES


def _is_staff(user: Any) -> bool:
    return bool(user.role in STAFF_ROLES)


def _is_assignee(user: Any, item: Any) -> bool:
    assignee_id = getattr(item, "assignee_id", None)
    return assignee_id is not None and assignee_id == user.pk


def _is_reporter_of(user: Any, item: Any) -> bool:
    reporter_id = getattr(item, "reporter_id", None)
    return reporter_id is not None and reporter_id == user.pk


def editable_fields(user: Any, item: Any) -> frozenset[str]:
    """Return the item fields the user may change now (empty: no edit right).

    A Triager or Admin edits every field of any item. A Reporter edits all fields of an own
    item only while it is New. The assignee edits description and bug details while the item
    is not Completed. The rights add up for a user who is both reporter and assignee.
    """
    if item is None or not _is_active(user):
        return frozenset()
    if _is_staff(user):
        return FULL_EDIT_FIELDS
    fields: frozenset[str] = frozenset()
    if _is_reporter_of(user, item) and item.status == NEW:
        fields |= FULL_EDIT_FIELDS
    if _is_assignee(user, item) and item.status != COMPLETED:
        fields |= ASSIGNEE_EDIT_FIELDS
    return fields


def allowed_transition(user: Any, item: Any, to: str) -> bool:
    """True when the user may move the item from its current status to ``to`` (SEC-029)."""
    if item is None or not _is_active(user):
        return False
    roles = TRANSITIONS.get((item.status, to))
    if roles is None:
        return False
    if user.role in roles:
        return True
    return ASSIGNEE in roles and _is_assignee(user, item)


def _can_move_status(user: Any, item: Any) -> bool:
    return any(allowed_transition(user, item, to) for to in STATUSES)


def _can_upload(user: Any, item: Any) -> bool:
    """Attachment rights table, row Upload (UD-10, REQ-030, REQ-028)."""
    if item is None:
        return False
    if _is_staff(user):
        return True
    if _is_reporter_of(user, item) and item.status == NEW:
        return True
    return _is_assignee(user, item) and item.status != COMPLETED


def _can_remove_attachment(user: Any, item: Any, attachment: Any) -> bool:
    """Row Remove (DC-007): the uploader rule is decided here, never in a view.

    With ``attachment=None`` the action is refused for every role.
    """
    if item is None or attachment is None:
        return False
    if _is_staff(user):
        return True
    uploader_id = getattr(attachment, "uploaded_by_id", None)
    return uploader_id is not None and uploader_id == user.pk and _can_upload(user, item)


def can(user: Any, action: str, item: Any = None, attachment: Any = None) -> bool:
    """Decide whether ``user`` may perform ``action`` (on ``item`` and ``attachment``)."""
    if action not in ACTIONS or not _is_active(user):
        return False
    if action in ("capture", "view_items", "view_attachment"):
        return True
    if action in ("change_own_password", "end_other_sessions", "enrol_mfa"):
        return True
    if action in ("manage_users", "read_audit"):
        return bool(user.role == ADMIN)
    if action in ("set_priority", "set_rank", "set_assignee"):
        return _is_staff(user) and item is not None
    if action == "edit_fields":
        return bool(editable_fields(user, item))
    if action == "move_status":
        return _can_move_status(user, item)
    if action == "upload":
        return _can_upload(user, item)
    if action == "remove_attachment":
        return _can_remove_attachment(user, item, attachment)
    return False
