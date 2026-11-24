"""Forms of the Admin user screens (MOD-005, SEC-031, SEC-074).

One form per action with explicit fields; a key that is not a field is never read, so an extra
``password`` field on the create form is ignored (REQ-063). Limits follow DAT-001
(``ck_user_login_name``, ``ck_user_display_name``, ``ck_user_role``).
"""

from __future__ import annotations

import unicodedata
from typing import Final

from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator

ROLE_CHOICES: Final = (("Reporter", "Reporter"), ("Triager", "Triager"), ("Admin", "Admin"))

# One fixed pattern, anchored with \A and \Z (``$`` would accept a trailing newline).
LOGIN_NAME_VALIDATOR: Final = RegexValidator(r"\A[A-Za-z0-9._-]{3,64}\Z")


def no_control_characters(value: str) -> None:
    """Refuse any control character (Unicode category Cc), as ``ck_user_display_name`` does."""
    if any(unicodedata.category(char) == "Cc" for char in value):
        raise ValidationError("control character", code="control")


class UserCreateForm(forms.Form):
    """API-023: login name, display name and role. There is no password field."""

    login_name = forms.CharField(max_length=64, strip=False, validators=[LOGIN_NAME_VALIDATOR])
    display_name = forms.CharField(min_length=1, max_length=100, validators=[no_control_characters])
    role = forms.ChoiceField(choices=ROLE_CHOICES)


class RoleForm(forms.Form):
    """API-024: the new role, one of the three."""

    role = forms.ChoiceField(choices=ROLE_CHOICES)
