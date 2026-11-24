"""Forms of the item screens (MOD-006, SEC-031, SEC-074).

One form for capture and for edit, with an explicit field set per use: a key that is not a field
of the form in use is never read, so ``reporter``, ``created``, ``status``, ``version`` of a
capture or a ``title`` posted by an assignee are ignored (REQ-006, SEC-025, SEC-026). The form
class is chosen by ``can()`` in the view: ``editable_fields`` gives the allowed names.

Limits follow DAT-004 (``ck_item_title``, ``ck_item_description``, ``ck_item_bug_len``,
``ck_item_bug_only``). Line breaks are normalised to ``\n`` and text is stripped, so a limit
counts what the user sees. An empty bug detail is stored as NULL ("Not provided").
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any, Final

from django import forms
from django.core.exceptions import ValidationError

from items.service import BUG_FIELDS, PRIORITY_IDS, TYPES
from policy.rules import STATUSES

TITLE_MAX: Final = 200
DESCRIPTION_MAX: Final = 10_000
BUG_MAX: Final = 5_000

LABELS: Final = {
    "title": "Title",
    "description": "Description",
    "type": "Type",
    "priority": "Priority",
    "bug_steps": "Steps to reproduce",
    "bug_expected": "Expected behaviour",
    "bug_actual": "Actual behaviour",
}
LIMITS: Final = {
    "title": TITLE_MAX,
    "description": DESCRIPTION_MAX,
    "bug_steps": BUG_MAX,
    "bug_expected": BUG_MAX,
    "bug_actual": BUG_MAX,
}
ALL_FIELDS: Final = frozenset(
    {"title", "description", "type", "priority", "bug_steps", "bug_expected", "bug_actual"}
)


class _Text(forms.CharField):
    """A text field with ``\r\n`` and ``\r`` turned into ``\n`` before it is stripped."""

    def to_python(self, value: Any) -> Any:
        if isinstance(value, str):
            value = value.replace("\r\n", "\n").replace("\r", "\n")
        return super().to_python(value)


class ItemForm(forms.Form):
    """Capture (all seven fields) or edit (the fields ``allowed`` for the user)."""

    title = _Text(max_length=TITLE_MAX)
    description = _Text(max_length=DESCRIPTION_MAX)
    type = forms.ChoiceField(choices=[(name, name) for name in TYPES])
    priority = forms.ChoiceField(choices=[(name, name) for name in PRIORITY_IDS])
    bug_steps = _Text(max_length=BUG_MAX, required=False, empty_value=None)
    bug_expected = _Text(max_length=BUG_MAX, required=False, empty_value=None)
    bug_actual = _Text(max_length=BUG_MAX, required=False, empty_value=None)

    def __init__(
        self,
        data: Any,
        *,
        allowed: Iterable[str] = ALL_FIELDS,
        item_type: str | None = None,
    ) -> None:
        """``allowed`` are the field names in use; ``item_type`` is the stored type, used when
        the type itself may not be edited (the assignee)."""
        super().__init__(data)
        names = set(allowed)
        for name in list(self.fields):
            if name not in names:
                del self.fields[name]
        self.item_type = item_type
        self.bug_only_fields: list[str] = []

    def clean(self) -> dict[str, Any]:
        cleaned: dict[str, Any] = super().clean() or {}
        if "type" in self.fields:
            if "type" in self.errors:
                return cleaned  # no type to judge the bug details by
            effective = cleaned.get("type")
        else:
            effective = self.item_type
        if effective != "bug":
            filled = [
                name
                for name in BUG_FIELDS
                if name in self.fields and name not in self.errors and cleaned.get(name)
            ]
            self.bug_only_fields = filled
            for name in filled:
                self.add_error(name, ValidationError("bug only", code="bug_only"))
        return cleaned

    def error_codes(self) -> dict[str, str]:
        """The first error code of each invalid field (``required``, ``max_length``, ...)."""
        return {
            name: errors[0].code or "invalid"
            for name, errors in self.errors.as_data().items()
            if errors
        }


# --- the action forms of API-013 to API-015 (one form per action, SEC-074) ----------------------

_VERSION_SHAPE: Final = re.compile(r"[0-9]{1,10}")
_ID_SHAPE: Final = re.compile(r"[0-9]{1,10}")
VERSION_MAX: Final = 4_294_967_295


class VersionField(forms.Field):
    """The item version a form was built from: digits only, within the column range (SEC-031)."""

    def to_python(self, value: Any) -> int | None:
        if not isinstance(value, str) or not _VERSION_SHAPE.fullmatch(value):
            raise ValidationError("not a version", code="invalid")
        number = int(value)
        if number > VERSION_MAX:
            raise ValidationError("not a version", code="invalid")
        return number


class StatusForm(forms.Form):
    """API-013: ``to`` must be exactly one of the four statuses (no strip, no case folding)."""

    to = forms.ChoiceField(choices=[(name, name) for name in STATUSES])
    version = VersionField()


class PriorityForm(forms.Form):
    """API-014: ``priority`` must be exactly one of the four level names."""

    priority = forms.ChoiceField(choices=[(name, name) for name in PRIORITY_IDS])
    version = VersionField()


class AssigneeForm(forms.Form):
    """API-015: ``assignee`` is a user id, or present and empty to clear; absent is invalid.

    Whether the user exists and is enabled is decided against the database in the view and again
    under the row lock in the service; ``assignee_id`` is None for "clear".
    """

    assignee = forms.CharField(required=False, strip=False)
    version = VersionField()

    def clean(self) -> dict[str, Any]:
        cleaned: dict[str, Any] = super().clean() or {}
        value = self.data.get("assignee")
        if not isinstance(value, str) or (value != "" and not _ID_SHAPE.fullmatch(value)):
            self.add_error("assignee", ValidationError("not a user id", code="invalid"))
            return cleaned
        cleaned["assignee_id"] = int(value) if value else None
        return cleaned


class PositionField(forms.Field):
    """A 1-based rank position as digits only (SEC-031); its range is the level's size, which the
    view checks against the database (and the service again under the lock)."""

    def to_python(self, value: Any) -> int | None:
        if not isinstance(value, str) or not _ID_SHAPE.fullmatch(value):
            raise ValidationError("not a position", code="invalid")
        return int(value)


class RankForm(forms.Form):
    """API-016: ``position`` and ``version``; the level is read from the item, never the request."""

    position = PositionField()
    version = VersionField()


class MoveForm(forms.Form):
    """API-017: ``direction`` must be exactly ``up`` or ``down`` (no strip, no case folding)."""

    direction = forms.ChoiceField(choices=[("up", "up"), ("down", "down")])
    version = VersionField()
