"""TC-074, TC-285, TC-286: the policy matrices and the ``@policy`` loader (MOD-002).

The expected values are written here from ``requirements.md`` (status transitions, REQ-026 to
REQ-028, attachment rights table UD-10), not read from the policy module, so a wrong table in
the module shows up as a difference.
"""

from __future__ import annotations

import itertools
from types import SimpleNamespace
from typing import Any

import pytest
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.test import RequestFactory

import policy.decorators as policy_decorators
from policy import allowed_transition, can, editable_fields, make_attachment_loader, policy

STATUSES = ("New", "In progress", "Ready for testing", "Completed")
KINDS = ("reporter", "assignee", "triager", "admin")
ROLE_OF = {"reporter": "Reporter", "assignee": "Reporter", "triager": "Triager", "admin": "Admin"}
USER_PK = {"reporter": 11, "assignee": 12, "triager": 13, "admin": 14}
OTHER_PK = 99

# requirements.md, "Status transitions": (from, to) -> staff may, assignee of the item may.
TRANSITION_TABLE = {
    ("New", "In progress"): (True, False),
    ("In progress", "Ready for testing"): (True, True),
    ("Ready for testing", "Completed"): (True, False),
    ("Ready for testing", "In progress"): (True, False),
    ("Completed", "New"): (True, False),
}


def make_user(kind: str) -> Any:
    return SimpleNamespace(
        pk=USER_PK[kind], role=ROLE_OF[kind], is_authenticated=True, is_enabled=True
    )


def make_item(kind: str, status: str, owns: bool) -> Any:
    """An item the user ``kind`` may own (reporter) and may be assigned to (assignee)."""
    return SimpleNamespace(
        pk=500,
        status=status,
        reporter_id=USER_PK[kind] if owns else OTHER_PK,
        assignee_id=USER_PK["assignee"] if kind == "assignee" else None,
    )


def is_staff(kind: str) -> bool:
    return kind in ("triager", "admin")


def expected_transition(kind: str, status: str, to: str) -> bool:
    entry = TRANSITION_TABLE.get((status, to))
    if entry is None:
        return False
    staff_may, assignee_may = entry
    return (is_staff(kind) and staff_may) or (kind == "assignee" and assignee_may)


def expected_edit(kind: str, status: str, owns: bool) -> bool:
    if is_staff(kind):
        return True
    return (kind == "reporter" and owns and status == "New") or (
        kind == "assignee" and status != "Completed"
    )


def expected_upload(kind: str, status: str, owns: bool) -> bool:
    return expected_edit(kind, status, owns)


@pytest.mark.tc("TC-074")
def test_transition_and_edit_matrix_equals_the_requirement_tables() -> None:
    differences: list[str] = []
    for kind, status, owns in itertools.product(KINDS, STATUSES, (True, False)):
        user = make_user(kind)
        item = make_item(kind, status, owns)
        for to in STATUSES:
            if allowed_transition(user, item, to) != expected_transition(kind, status, to):
                differences.append(f"transition {kind} {status}->{to}")
        move_expected = any(expected_transition(kind, status, to) for to in STATUSES)
        checks = {
            "move_status": move_expected,
            "edit_fields": expected_edit(kind, status, owns),
            "upload": expected_upload(kind, status, owns),
            "set_priority": is_staff(kind),
            "set_rank": is_staff(kind),
            "set_assignee": is_staff(kind),
            "view_items": True,
            "capture": True,
            "manage_users": kind == "admin",
            "read_audit": kind == "admin",
        }
        for action, expected in checks.items():
            if can(user, action, item) != expected:
                differences.append(f"{action} {kind} {status} owns={owns}")
    assert differences == []


@pytest.mark.tc("TC-074")
def test_assignee_edits_description_and_bug_details_only() -> None:
    assignee = make_user("assignee")
    item = make_item("assignee", "In progress", owns=False)
    assert editable_fields(assignee, item) == {
        "description",
        "bug_steps",
        "bug_expected",
        "bug_actual",
    }
    assert editable_fields(assignee, make_item("assignee", "Completed", owns=False)) == set()
    assert "title" in editable_fields(make_user("triager"), item)


@pytest.mark.tc("TC-074")
def test_unknown_action_anonymous_and_disabled_users_are_refused() -> None:
    item = make_item("admin", "New", owns=False)
    assert not can(make_user("admin"), "delete_everything", item)
    assert not can(None, "view_items")
    assert not can(SimpleNamespace(pk=1, role="Admin", is_authenticated=False), "view_items")
    disabled = SimpleNamespace(pk=1, role="Admin", is_authenticated=True, is_enabled=False)
    assert not can(disabled, "view_items")
    unknown_role = SimpleNamespace(pk=1, role="Root", is_authenticated=True, is_enabled=True)
    assert not can(unknown_role, "view_items")


@pytest.mark.tc("TC-285")
def test_remove_attachment_matrix_equals_the_attachment_rights_table() -> None:
    differences: list[str] = []
    for kind, status, owns, is_uploader in itertools.product(
        KINDS, STATUSES, (True, False), (True, False)
    ):
        user = make_user(kind)
        item = make_item(kind, status, owns)
        attachment = SimpleNamespace(pk=7, uploaded_by_id=user.pk if is_uploader else OTHER_PK)
        expected = is_staff(kind) or (is_uploader and expected_upload(kind, status, owns))
        if can(user, "remove_attachment", item, attachment) != expected:
            differences.append(f"{kind} {status} owns={owns} uploader={is_uploader}")
    assert differences == []


@pytest.mark.tc("TC-285")
def test_uploader_loses_the_right_when_the_item_moves_on() -> None:
    reporter = make_user("reporter")
    own = SimpleNamespace(pk=7, uploaded_by_id=reporter.pk)
    assert can(reporter, "remove_attachment", make_item("reporter", "New", True), own)
    assert not can(reporter, "remove_attachment", make_item("reporter", "In progress", True), own)
    assignee = make_user("assignee")
    own = SimpleNamespace(pk=8, uploaded_by_id=assignee.pk)
    assert can(assignee, "remove_attachment", make_item("assignee", "In progress", False), own)
    assert not can(assignee, "remove_attachment", make_item("assignee", "Completed", False), own)


def _find_item(item_id: Any) -> Any:
    return SimpleNamespace(pk=item_id, status="New", reporter_id=1, assignee_id=None)


def _find_attachment(att_id: Any, item_id: Any) -> Any:
    # attachment 7 belongs to item 100 only
    if att_id == 7 and item_id == 100:
        return SimpleNamespace(pk=7, uploaded_by_id=1)
    return None


@pytest.mark.tc("TC-286")
def test_attachment_none_is_refused_even_for_admin() -> None:
    admin = make_user("admin")
    assert can(admin, "remove_attachment", make_item("admin", "New", False)) is False
    assert can(admin, "remove_attachment", make_item("admin", "New", False), None) is False


@pytest.mark.tc("TC-286")
def test_loader_gives_404_before_can_and_returns_both_objects_for_a_matching_pair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    real_can = policy_decorators.can

    def counting_can(*args: Any, **kwargs: Any) -> bool:
        calls.append("can")
        return real_can(*args, **kwargs)

    monkeypatch.setattr(policy_decorators, "can", counting_can)
    loader = make_attachment_loader(_find_item, _find_attachment)

    @policy("remove_attachment", loader=loader)
    def view(request: Any, item_id: int, att_id: int) -> HttpResponse:
        return HttpResponse("done")

    factory = RequestFactory()
    request = factory.post("/x")
    request.user = make_user("admin")  # type: ignore[assignment]

    with pytest.raises(Http404):
        view(request, item_id=200, att_id=7)  # attachment 7 belongs to item 100
    assert calls == []

    response = view(request, item_id=100, att_id=7)
    assert response.status_code == 200
    assert calls == ["can"]
    assert request.policy_item.pk == 100  # type: ignore[attr-defined]
    assert request.policy_attachment.pk == 7  # type: ignore[attr-defined]


@pytest.mark.tc("TC-286")
def test_refused_user_gets_permission_denied_and_the_denial_is_marked() -> None:
    loader = make_attachment_loader(_find_item, _find_attachment)

    @policy("remove_attachment", loader=loader)
    def view(request: Any, item_id: int, att_id: int) -> HttpResponse:
        raise AssertionError("the view must not run")

    request = RequestFactory().post("/x")
    request.user = make_user("reporter")  # type: ignore[assignment]
    with pytest.raises(PermissionDenied):
        view(request, item_id=100, att_id=7)  # uploaded_by_id 1, caller 11
    assert request.tracker_policy_denial == ("attachment", 7)  # type: ignore[attr-defined]
