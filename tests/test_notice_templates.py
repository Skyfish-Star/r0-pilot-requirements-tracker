"""INC-11 test: the notice element of every landing template and fragment target (TC-284).

No database: the templates are rendered with generated contexts. TC-284 (NFR-008, SEC-034):
each template holds exactly one notice element before the content, ``role="status"`` for a
confirmation and ``role="alert"`` for an error, empty when no notice is given, and none carries a
``style`` attribute.

Templates: the base template; the landing templates SCR-001 (login), SCR-004 (enrolment),
SCR-006 (item list), SCR-008 (item view) and SCR-011 (user list); and the four fragment targets of
ux-design.md ("Notice area"): the action area (``_actions_response.html``), the attachments panel
(``_panel_response.html``), the level table body (``_level.html``) and the user row area
(``_user_row.html``). The item list fragment ``_list.html`` is an extra. An empty notice element
carries no role; the role comes with the text.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from django.template.loader import render_to_string

from tracker.messages import TEXT

CONFIRMATION = TEXT["msg.attachment_removed"]
ERROR = TEXT["msg.upload_type"]

NOTICE_ELEMENT = re.compile(r"<(?:div|td)([^>]*data-notice[^>]*)>(.*?)</(?:div|td)>", re.S)


def _item() -> SimpleNamespace:
    moment = datetime(2025, 3, 4, 5, 6, 7, tzinfo=UTC)
    return SimpleNamespace(
        pk=8,
        title="A generated title",
        type="requirement",
        priority=SimpleNamespace(name="High"),
        status="New",
        level_rank=3,
        version=1,
        reporter=SimpleNamespace(display_name="Rita"),
        assignee=None,
        assignee_id=None,
        created_at=moment,
        updated_at=moment,
        description="A generated description.",
        bug_steps=None,
        bug_expected=None,
        bug_actual=None,
    )


def _base() -> dict[str, Any]:
    return {}


def _login() -> dict[str, Any]:
    return {"next": "/"}


def _enrol() -> dict[str, Any]:
    return {"codes": None, "forced_message": None}


def _item_list() -> dict[str, Any]:
    return {
        "has_items": False,
        "empty_text": TEXT["msg.list_empty"],
        "statuses": ("New", "In progress", "Ready for testing", "Completed"),
        "types": ("requirement", "bug"),
    }


def _item_view() -> dict[str, Any]:
    return {
        "item": _item(),
        "can_edit": False,
        "read_only": True,
        "read_only_text": TEXT["msg.read_only"],
        "no_attachments_text": TEXT["msg.no_attachments"],
        "bug_details": [],
    }


def _users() -> dict[str, Any]:
    return {"rows": [], "roles": ("Reporter", "Triager", "Admin")}


def _actions() -> dict[str, Any]:
    return {**_item_view(), "item": _item()}


def _level() -> dict[str, Any]:
    return {"level": {"name": "High", "priority_id": 2, "items": []}, "show_move": False}


def _user_row() -> dict[str, Any]:
    row = {
        "id": 4,
        "display_name": "Rita Row",
        "login_name": "rita",
        "role": "Reporter",
        "state": "Enabled",
        "mfa": "Not enrolled",
        "is_enabled": True,
        "anonymised": False,
        "locked": False,
        "is_self": False,
    }
    return {"row": row, "roles": ("Reporter", "Triager", "Admin")}


def _panel() -> dict[str, Any]:
    return {
        "item": _item(),
        "panel": {"rows": [], "count": 0, "limit": 5, "show_upload": False, "show_full": False},
        "no_attachments_text": TEXT["msg.no_attachments"],
    }


# (template, context, marker of the content that must come after the notice element)
TEMPLATES: dict[str, tuple[str, dict[str, Any], str]] = {
    "base": ("base.html", _base(), "</main>"),
    "SCR-001 login": ("accounts/login.html", _login(), "<h1"),
    "SCR-004 enrol": ("accounts/enrol.html", _enrol(), "<h1"),
    "SCR-006 item list": ("items/list.html", _item_list(), "<h1"),
    "SCR-008 item view": ("items/view.html", _item_view(), "<h1"),
    "SCR-011 user list": ("usermgmt/list.html", _users(), "<h1"),
    "action area": ("items/_actions_response.html", _actions(), 'id="action-area"'),
    "attachments panel": ("attachments/_panel_response.html", _panel(), 'id="attachments-panel"'),
    "level table body": ("items/_level.html", _level(), "</tbody>"),
    "user row area": ("usermgmt/_user_row.html", _user_row(), "Rita Row"),
    "item list fragment": ("items/_list.html", _item_list(), "<p>"),
}


def _render(name: str, **notice: str | None) -> tuple[str, str, str]:
    """The page, and the attributes and text of its one notice element."""
    template, context, marker = TEMPLATES[name]
    page = render_to_string(
        template, {**context, "notice_text": None, "error_text": None, **notice}
    )
    found = NOTICE_ELEMENT.findall(page)
    assert len(found) == 1, f"{name}: {len(found)} notice elements"
    assert page.count("data-notice") == 1
    # The one notice element comes before the content of the template.
    assert page.index("data-notice") < page.index(marker, page.index("data-notice"))
    return page, found[0][0], found[0][1]


@pytest.mark.tc("TC-284")
@pytest.mark.parametrize("name", list(TEMPLATES))
def test_a_template_without_a_notice_has_one_empty_notice_element(name: str) -> None:
    page, attributes, inner = _render(name)
    assert inner.strip() == ""
    assert 'role="alert"' not in attributes
    assert "style=" not in page


@pytest.mark.tc("TC-284")
@pytest.mark.parametrize("name", list(TEMPLATES))
def test_a_confirmation_is_one_status_element_before_the_content(name: str) -> None:
    page, attributes, inner = _render(name, notice_text=CONFIRMATION)
    assert 'role="status"' in attributes and 'role="alert"' not in attributes
    assert CONFIRMATION in inner and page.count(CONFIRMATION) == 1
    assert "style=" not in page


@pytest.mark.tc("TC-284")
@pytest.mark.parametrize("name", list(TEMPLATES))
def test_an_error_is_one_alert_element_before_the_content(name: str) -> None:
    page, attributes, inner = _render(name, error_text=ERROR)
    assert 'role="alert"' in attributes and 'role="status"' not in attributes
    assert ERROR in inner and page.count(ERROR) == 1
    assert "style=" not in page


@pytest.mark.tc("TC-284")
def test_the_two_response_templates_swap_the_notice_element_out_of_band() -> None:
    for name in ("action area", "attachments panel"):
        _, attributes, _ = _render(name, notice_text=CONFIRMATION)
        assert 'hx-swap-oob="outerHTML"' in attributes
    for name in ("base", "SCR-008 item view", "item list fragment"):
        _, attributes, _ = _render(name, notice_text=CONFIRMATION)
        assert "hx-swap-oob" not in attributes
