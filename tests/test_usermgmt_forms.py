"""INC-05 tests of the create form rules (API-023, REQ-066). No database: they run locally.

They map to no TC; TC-056, TC-228 and TC-229 check the same boundaries through the endpoint in
``test_usermgmt.py``. Every value is generated.
"""

from __future__ import annotations

import pytest

from usermgmt.forms import UserCreateForm


def _form(**fields: str) -> UserCreateForm:
    data = {"login_name": "valid.name", "display_name": "Valid Name", "role": "Reporter", **fields}
    return UserCreateForm(data)


@pytest.mark.parametrize(
    "login_name",
    ["ab", "d" * 65, "ab cd", "ab@cd", "", "abc\n", " abc", "abc ", "ab\x00c", "abéc", "a/b/c"],
)
def test_the_form_refuses_other_login_name_shapes(login_name: str) -> None:
    form = _form(login_name=login_name)
    assert not form.is_valid() and set(form.errors) == {"login_name"}


@pytest.mark.parametrize("login_name", ["abc", "c" * 64, "a.b_c-d", "AbC123", "-abc."])
def test_the_form_accepts_the_allowed_login_names(login_name: str) -> None:
    form = _form(login_name=login_name)
    assert form.is_valid() and form.cleaned_data["login_name"] == login_name


@pytest.mark.parametrize("display_name", ["", "   ", "z" * 101, "a\x07b", "a\nb", "a\x7fb"])
def test_the_form_refuses_other_display_names(display_name: str) -> None:
    form = _form(display_name=display_name)
    assert not form.is_valid() and set(form.errors) == {"display_name"}


@pytest.mark.parametrize("role", ["Owner", "", "admin", "Reporter "])
def test_the_form_refuses_other_roles(role: str) -> None:
    form = _form(role=role)
    assert not form.is_valid() and set(form.errors) == {"role"}


def test_the_form_has_no_password_field_and_ignores_extra_keys() -> None:
    form = _form(password="Chosen-By-Admin-1", is_enabled="0", role="Admin")
    assert form.is_valid()
    assert set(form.cleaned_data) == {"login_name", "display_name", "role"}
