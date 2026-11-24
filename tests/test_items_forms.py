"""INC-07 tests that need no database (they map to no TC): the item form, the template filters and
the templates rendered from plain contexts. They run locally with ``pytest -m "not db"``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from django.template.loader import render_to_string

from items.forms import ALL_FIELDS, ItemForm
from items.templatetags.itemtags import assignee_label, utc_iso, utc_text
from policy.rules import editable_fields
from tracker.messages import TEXT

TEMPLATES = Path(__file__).resolve().parent.parent / "src" / "items" / "templates" / "items"
SEMGREP_MARKER = "{# nosemgrep: python.django.security.django-no-csrf-token.django-no-csrf-token #}"


def capture_post(**overrides: str) -> dict[str, str]:
    data = {"title": "A title", "description": "A description", "type": "bug", "priority": "High"}
    data.update(overrides)
    return data


def test_a_valid_capture_form_cleans_to_the_stored_shape() -> None:
    form = ItemForm(capture_post(bug_steps="  step one \r\nstep two  "))
    assert form.is_valid(), form.errors
    assert form.cleaned_data["title"] == "A title"
    assert form.cleaned_data["bug_steps"] == "step one \nstep two"  # CRLF becomes LF, stripped
    assert form.cleaned_data["bug_expected"] is None  # empty means "Not provided"
    assert form.cleaned_data["bug_actual"] is None


def test_keys_that_are_not_fields_are_never_read() -> None:
    form = ItemForm(
        capture_post(reporter="5", status="Completed", version="9", level_rank="3", created="x")
    )
    assert form.is_valid()
    assert set(form.cleaned_data) == set(ALL_FIELDS)


@pytest.mark.parametrize(
    ("overrides", "field", "code"),
    [
        ({"title": ""}, "title", "required"),
        ({"title": "   "}, "title", "required"),
        ({"title": "x" * 201}, "title", "max_length"),
        ({"description": ""}, "description", "required"),
        ({"description": "x" * 10_001}, "description", "max_length"),
        ({"type": "task"}, "type", "invalid_choice"),
        ({"type": "BUG"}, "type", "invalid_choice"),
        ({"priority": "Urgent"}, "priority", "invalid_choice"),
        ({"priority": "high"}, "priority", "invalid_choice"),
        ({"bug_steps": "x" * 5_001}, "bug_steps", "max_length"),
        ({"bug_expected": "x" * 5_001}, "bug_expected", "max_length"),
        ({"bug_actual": "x" * 5_001}, "bug_actual", "max_length"),
    ],
)
def test_each_limit_and_each_choice_is_refused_with_its_code(
    overrides: dict[str, str], field: str, code: str
) -> None:
    form = ItemForm(capture_post(**overrides))
    assert not form.is_valid()
    assert form.error_codes()[field] == code


def test_a_missing_field_is_required() -> None:
    data = capture_post()
    del data["type"], data["priority"]
    form = ItemForm(data)
    assert not form.is_valid()
    assert form.error_codes() == {"type": "required", "priority": "required"}


@pytest.mark.parametrize(
    "limit_field",
    [("title", 200), ("description", 10_000), ("bug_steps", 5_000)],
    ids=lambda pair: pair[0],
)
def test_the_limit_itself_is_accepted(limit_field: tuple[str, int]) -> None:
    name, limit = limit_field
    assert ItemForm(capture_post(**{name: "y" * limit})).is_valid()


def test_four_byte_characters_count_as_one_character() -> None:
    emoji = "\N{GRINNING FACE}" * 200
    assert ItemForm(capture_post(title=emoji)).is_valid()
    assert not ItemForm(capture_post(title=emoji + "\N{GRINNING FACE}")).is_valid()


def test_bug_details_with_type_requirement_are_refused_and_name_the_filled_fields() -> None:
    form = ItemForm(capture_post(type="requirement", bug_steps="s", bug_actual="a"))
    assert not form.is_valid()
    assert form.error_codes() == {"bug_steps": "bug_only", "bug_actual": "bug_only"}
    assert form.bug_only_fields == ["bug_steps", "bug_actual"]
    assert ItemForm(capture_post(type="requirement")).is_valid()  # no details, no problem


def test_a_whitespace_only_bug_detail_is_not_a_detail() -> None:
    form = ItemForm(capture_post(type="requirement", bug_steps="  \r\n "))
    assert form.is_valid()
    assert form.cleaned_data["bug_steps"] is None


def test_an_invalid_type_does_not_also_report_bug_only() -> None:
    form = ItemForm(capture_post(type="task", bug_steps="s"))
    assert form.error_codes() == {"type": "invalid_choice"}


def test_the_edit_form_has_only_the_fields_the_role_may_edit() -> None:
    asg = SimpleNamespace(pk=7, role="Reporter", is_authenticated=True, is_enabled=True)
    item = SimpleNamespace(status="In progress", reporter_id=1, assignee_id=7, type="bug")
    allowed = editable_fields(asg, item)
    form = ItemForm(
        {"title": "forged", "type": "requirement", "description": "d", "bug_steps": "s"},
        allowed=allowed,
        item_type=item.type,
    )
    assert set(form.fields) == {"description", "bug_steps", "bug_expected", "bug_actual"}
    assert form.is_valid() and "title" not in form.cleaned_data and "type" not in form.cleaned_data


def test_the_assignee_of_a_requirement_cannot_add_bug_details() -> None:
    allowed = {"description", "bug_steps", "bug_expected", "bug_actual"}
    form = ItemForm(
        {"description": "d", "bug_steps": "s"}, allowed=allowed, item_type="requirement"
    )
    assert not form.is_valid()
    assert form.error_codes() == {"bug_steps": "bug_only"}
    assert ItemForm({"description": "d"}, allowed=allowed, item_type="requirement").is_valid()


def test_the_utc_filters_print_the_stored_instant_in_utc() -> None:
    moment = datetime(2025, 3, 4, 7, 6, 7, 123456, tzinfo=timezone(timedelta(hours=2)))
    assert utc_text(moment) == "2025-03-04 05:06:07"
    assert utc_iso(moment) == "2025-03-04T05:06:07Z"
    assert utc_text(None) == "" and utc_iso(None) == ""


def test_the_assignee_label_covers_none_enabled_and_disabled() -> None:
    assert assignee_label(None) == "No assignee"
    assert assignee_label(SimpleNamespace(is_enabled=True, display_name="Ann")) == "Ann"
    assert assignee_label(SimpleNamespace(is_enabled=False, display_name="Ann")) == "Ann (disabled)"
    placeholder = SimpleNamespace(is_enabled=False, display_name="Anonymised user 4")
    assert assignee_label(placeholder) == "Anonymised user 4 (disabled)"


def _fields(**values: Any) -> dict[str, dict[str, Any]]:
    names = ("title", "description", "type", "priority", "bug_steps", "bug_expected", "bug_actual")
    return {
        name: {
            "name": name,
            "label": name.capitalize(),
            "value": values.get(name, ""),
            "limit": 200,
            "error": "",
            "invalid": False,
            "editable": True,
            "long": name in ("description", "bug_steps", "bug_expected", "bug_actual"),
            "current": None,
        }
        for name in names
    }


def _form_context(mode: str, **extra: Any) -> dict[str, Any]:
    context = {
        "mode": mode,
        "item": SimpleNamespace(pk=3),
        "action": "/items/new" if mode == "capture" else "/items/3/edit",
        "cancel_url": "/items/",
        "version": "4",
        "fields": _fields(),
        "priorities": ("Critical", "High", "Medium", "Low"),
        "types": ("requirement", "bug"),
        "summary": [],
        "banner": "",
        "banner_kind": "",
    }
    context.update(extra)
    return context


def test_the_capture_form_offers_no_status_rank_reporter_or_date_and_preselects_nothing() -> None:
    page = render_to_string("items/form.html", _form_context("capture"))
    for name in ("status", "rank", "level_rank", "reporter", "created", "version"):
        assert f'name="{name}"' not in page
    assert "checked" not in page
    assert '<option value="" selected>Choose a priority</option>' in page
    assert page.index("Critical") < page.index("High") < page.index("Medium") < page.index("Low")
    assert "Capture item" in page and 'href="/items/"' in page


def test_the_edit_form_has_the_hidden_version_and_no_priority() -> None:
    page = render_to_string("items/form.html", _form_context("edit"))
    assert '<input type="hidden" name="version" value="4">' in page
    assert 'name="priority"' not in page and "Save changes" in page


def test_a_field_the_role_may_not_edit_is_plain_text_and_a_stale_page_shows_current_values() -> (
    None
):
    fields = _fields(title="Stored title", description="mine")
    fields["title"]["editable"] = False
    fields["description"]["current"] = "theirs"
    context = _form_context("edit", fields=fields, banner="Stale text.", banner_kind="stale")
    page = render_to_string("items/form.html", context)
    assert 'name="title"' not in page and "Stored title" in page
    assert "Current value:" in page and "theirs" in page
    assert "Stale text." in page and "Reload the latest version" in page


def test_the_list_fragment_has_its_notice_element_and_the_empty_text() -> None:
    context: dict[str, Any] = {
        "has_items": False,
        "empty_text": TEXT["msg.list_empty"],
        "notice_text": "A notice.",
    }
    fragment = render_to_string("items/_list.html", context)
    assert 'id="notice-area"' in fragment and "A notice." in fragment
    assert TEXT["msg.list_empty"] in fragment and "<table" not in fragment
    assert "<html" not in fragment


def test_the_list_has_one_table_body_per_level_and_the_move_column_only_when_asked() -> None:
    row = SimpleNamespace(
        pk=1,
        title="T",
        type="bug",
        status="New",
        level_rank=1,
        assignee=None,
        updated_at=datetime(2025, 1, 2, 3, 4, 5, tzinfo=UTC),
    )
    levels = [{"name": "High", "items": [row]}, {"name": "Low", "items": [row]}]
    base: dict[str, Any] = {"has_items": True, "levels": levels, "empty_text": ""}
    with_move = render_to_string("items/_list.html", {**base, "show_move": True})
    without = render_to_string("items/_list.html", {**base, "show_move": False})
    assert with_move.count("<tbody>") == 2 and "Move</th>" in with_move
    assert "Move</th>" not in without
    assert "Items, ordered by priority and rank" in without and "No assignee" in without


@pytest.mark.parametrize("name", ["form.html"])
def test_the_form_line_keeps_the_csrf_token_and_the_scoped_semgrep_marker(name: str) -> None:
    """Semgrep's generic rule does not span the long form; the control is proved by the CSRF
    test of ``test_items.py`` (build report, Remaining findings)."""
    lines = [
        line
        for line in (TEMPLATES / name).read_text(encoding="utf-8").splitlines()
        if "<form" in line
    ]
    assert len(lines) == 1
    assert "{% csrf_token %}" in lines[0] and SEMGREP_MARKER in lines[0]


def test_no_template_of_the_items_writes_a_style_or_an_inline_handler() -> None:
    for path in TEMPLATES.glob("*.html"):
        source = path.read_text(encoding="utf-8")
        assert "style=" not in source and "<style" not in source, path.name
        assert "|safe" not in source and "mark_safe" not in source, path.name
        assert " onclick=" not in source and "<script" not in source, path.name


def _item(**overrides: Any) -> SimpleNamespace:
    moment = datetime(2025, 3, 4, 5, 6, 7, tzinfo=UTC)
    values: dict[str, Any] = {
        "pk": 8,
        "title": "Item <b>title</b>",
        "type": "bug",
        "priority": SimpleNamespace(name="High"),
        "status": "New",
        "level_rank": 3,
        "reporter": SimpleNamespace(display_name="Rita"),
        "assignee": None,
        "created_at": moment,
        "updated_at": moment,
        "description": "Line one\nLine two",
        "bug_steps": "do this",
        "bug_expected": None,
        "bug_actual": "",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _view_context(item: SimpleNamespace, **extra: Any) -> dict[str, Any]:
    context: dict[str, Any] = {
        "item": item,
        "can_edit": True,
        "read_only": False,
        "read_only_text": TEXT["msg.read_only"],
        "no_attachments_text": TEXT["msg.no_attachments"],
        "bug_details": [
            ("Steps to reproduce", item.bug_steps),
            ("Expected behaviour", item.bug_expected),
            ("Actual behaviour", item.bug_actual),
        ],
    }
    context.update(extra)
    return context


def test_the_item_page_renders_every_field_escaped_with_visible_utc_dates() -> None:
    page = render_to_string("items/view.html", _view_context(_item()))
    assert "&lt;b&gt;title&lt;/b&gt;" in page and "<b>title</b>" not in page
    assert '<dt class="col-sm-3">Rank position</dt><dd class="col-sm-9">3</dd>' in page
    assert '<dt class="col-sm-3">Assignee</dt><dd class="col-sm-9">No assignee</dd>' in page
    assert '<time datetime="2025-03-04T05:06:07Z">2025-03-04 05:06:07</time>' in page
    assert "(UTC: 2025-03-04 05:06:07)" in page
    assert page.count("Not provided") == 2 and "do this" in page  # expected and actual are empty
    assert 'href="/items/8/edit"' in page and "No attachments" in page


def test_the_item_page_of_a_requirement_has_no_bug_block_and_a_read_only_user_gets_the_note() -> (
    None
):
    context = _view_context(_item(type="requirement"), can_edit=False, read_only=True)
    page = render_to_string("items/view.html", context)
    assert "Bug details" not in page and "Not provided" not in page
    assert "/edit" not in page and TEXT["msg.read_only"] in page


def test_the_list_page_keeps_the_filter_controls_and_selects_the_active_filter() -> None:
    context: dict[str, Any] = {
        "has_items": False,
        "empty_text": TEXT["msg.filter_empty"],
        "status": "Completed",
        "type": "bug",
        "statuses": ("New", "In progress", "Ready for testing", "Completed"),
        "types": ("requirement", "bug"),
    }
    page = render_to_string("items/list.html", context)
    assert '<option value="Completed" selected>Completed</option>' in page
    assert '<option value="bug" selected>Bug</option>' in page
    assert TEXT["msg.filter_empty"] in page and "Apply filter" in page and "Clear filters" in page
    assert page.count('id="notice-area"') == 1  # the one of the list fragment, none from the shell
