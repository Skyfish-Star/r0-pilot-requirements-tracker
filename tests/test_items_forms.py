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

from items.forms import ALL_FIELDS, AssigneeForm, ItemForm, PriorityForm, StatusForm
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


# --- INC-08: the action forms and the action area (no database) ---------------------------------


@pytest.mark.parametrize("to", ["In progress", "New", "Ready for testing", "Completed"])
def test_the_status_form_accepts_exactly_the_four_statuses(to: str) -> None:
    form = StatusForm({"to": to, "version": "7"})
    assert form.is_valid() and form.cleaned_data == {"to": to, "version": 7}


@pytest.mark.parametrize("to", ["Done", "", "in progress", "Completed ", " New", "NEW"])
def test_the_status_form_refuses_anything_else_without_stripping_or_folding_case(to: str) -> None:
    form = StatusForm({"to": to, "version": "1"})
    assert not form.is_valid() and set(form.errors) == {"to"}


def test_the_status_form_refuses_an_absent_to_and_does_not_read_other_keys() -> None:
    form = StatusForm({"version": "1", "status": "Completed", "rank": "1"})
    assert not form.is_valid() and set(form.errors) == {"to"}


@pytest.mark.parametrize("version", ["", "abc", "-1", "1.5", " 1", "1 ", "4294967296", "1" * 11])
def test_the_version_field_refuses_anything_but_digits_within_the_column_range(
    version: str,
) -> None:
    for form in (
        StatusForm({"to": "New", "version": version}),
        PriorityForm({"priority": "High", "version": version}),
        AssigneeForm({"assignee": "", "version": version}),
    ):
        assert "version" in form.errors


def test_the_version_field_accepts_the_largest_stored_value() -> None:
    assert PriorityForm({"priority": "Low", "version": "4294967295"}).is_valid()


@pytest.mark.parametrize("priority", ["Urgent", "", "high", "High ", "Medium2"])
def test_the_priority_form_refuses_an_unknown_level(priority: str) -> None:
    form = PriorityForm({"priority": priority, "version": "1"})
    assert not form.is_valid() and set(form.errors) == {"priority"}


def test_the_assignee_form_reads_an_id_clears_on_empty_and_refuses_the_rest() -> None:
    chosen = AssigneeForm({"assignee": "12", "version": "3"})
    assert chosen.is_valid() and chosen.cleaned_data["assignee_id"] == 12
    cleared = AssigneeForm({"assignee": "", "version": "3"})
    assert cleared.is_valid() and cleared.cleaned_data["assignee_id"] is None
    for bad in ("abc", "1.5", "-3", " 4", "4 ", "1" * 11):
        assert "assignee" in AssigneeForm({"assignee": bad, "version": "3"}).errors
    assert "assignee" in AssigneeForm({"version": "3"}).errors  # absent is not "clear"


def _action_context(**extra: Any) -> dict[str, Any]:
    context: dict[str, Any] = {
        "item": SimpleNamespace(
            pk=5,
            version=4,
            assignee_id=None,
            priority=SimpleNamespace(name="High"),
        ),
        "can_edit": True,
        "status_moves": ["In progress"],
        "can_set_priority": True,
        "can_set_assignee": True,
        "priorities": ("Critical", "High", "Medium", "Low"),
        "assignees": [{"id": 8, "name": "Ann"}],
        "no_assignee_text": TEXT["msg.no_assignee"],
        "read_only": False,
        "read_only_text": TEXT["msg.read_only"],
        "action_text": "",
    }
    context.update(extra)
    return context


def test_the_action_area_offers_the_panels_with_the_hidden_version_in_each_form() -> None:
    page = render_to_string("items/_actions.html", _action_context())
    assert page.count('name="version" value="4"') == 3
    assert 'name="to" value="In progress"' in page and "Move to In progress" in page
    assert '<option value="High" selected>High</option>' in page
    assert f'<option value="">{TEXT["msg.no_assignee"]}</option>' in page
    assert '<option value="8">Ann</option>' in page
    assert 'id="action-area"' in page and "Edit" in page


def test_the_action_area_shows_no_panel_to_a_user_without_rights() -> None:
    context = _action_context(
        can_edit=False,
        status_moves=[],
        can_set_priority=False,
        can_set_assignee=False,
        assignees=[],
        read_only=True,
    )
    page = render_to_string("items/_actions.html", context)
    assert "<form" not in page and TEXT["msg.read_only"] in page


def test_every_action_form_line_keeps_the_csrf_token_and_posts_to_its_endpoint() -> None:
    source = (TEMPLATES / "_actions.html").read_text(encoding="utf-8")
    form_lines = [line for line in source.splitlines() if "<form" in line]
    assert len(form_lines) == 3
    for line, endpoint in zip(form_lines, ("status", "priority", "assignee"), strict=True):
        assert "{% csrf_token %}" in line and f"/items/{{{{ item.pk }}}}/{endpoint}" in line
        assert 'hx-target="#action-area"' in line and 'hx-swap="outerHTML"' in line


def test_the_action_response_carries_the_facts_out_of_band_and_the_status_text() -> None:
    item = SimpleNamespace(
        pk=5,
        version=4,
        assignee_id=None,
        assignee=None,
        type="requirement",
        title="T",
        status="In progress",
        level_rank=2,
        description="D",
        priority=SimpleNamespace(name="High"),
        reporter=SimpleNamespace(display_name="Rae"),
        created_at=datetime(2025, 1, 2, 3, 4, 5, tzinfo=UTC),
        updated_at=datetime(2025, 1, 2, 3, 4, 5, tzinfo=UTC),
    )
    context = _action_context(item=item, action_text="Status changed to In progress.")
    page = render_to_string("items/_actions_response.html", context)
    assert "Status changed to In progress." in page
    assert 'id="item-facts" hx-swap-oob="true"' in page and "<html" not in page
    plain = render_to_string("items/_facts.html", context)
    assert "hx-swap-oob" not in plain and 'id="item-facts"' in plain
