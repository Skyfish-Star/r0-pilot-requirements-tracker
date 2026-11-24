"""Forms of the login and password screens (MOD-004, SEC-031, SEC-074).

One form per action with typed fields and explicit lengths; unknown form keys are never read.
Password fields are not stripped (a password may start or end with a space).
"""

from __future__ import annotations

from django import forms

from accounts.codes import CODE_MAX_LENGTH
from accounts.passwords import MAX_LENGTH

# Upper bound for the new-password fields only: a longer value is answered with the length
# message instead of being hashed, and a huge body never reaches the length check.
_INPUT_LIMIT = 1024


class LoginForm(forms.Form):
    login_name = forms.CharField(max_length=64)
    password = forms.CharField(max_length=MAX_LENGTH, strip=False)


class PasswordChangeForm(forms.Form):
    current_password = forms.CharField(max_length=MAX_LENGTH, strip=False)
    new_password = forms.CharField(max_length=_INPUT_LIMIT, strip=False)
    new_password2 = forms.CharField(max_length=_INPUT_LIMIT, strip=False)


class CodeForm(forms.Form):
    """The one ``code`` field of the login code step and the enrolment confirmation."""

    code = forms.CharField(max_length=CODE_MAX_LENGTH, strip=False)
