"""INC-07 tests: item capture, view, list and edit (API-009 to API-012; MOD-006, DAT-003, DAT-004).

TC-049, TC-069, TC-093 to TC-099, TC-101 to TC-105, TC-122 to TC-125, TC-129, TC-130, TC-276 and
TC-277 are the planned cases; the other tests have no TC and check what INC-07 builds around them
(audit entries, the version rules, the order of the checks, concurrency, CSRF, escaping). They
need MariaDB, so they run in CI (CD-01) and are deselected locally with ``-m "not db"``. Every
value is generated. ``urls_accounts`` is the real URL configuration plus one test route.
"""

from __future__ import annotations

import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from django.db import DatabaseError, connection
from django.test.utils import CaptureQueriesContext
from django.utils.html import escape

import audit
from accounts.models import User
from accounts_support import (
    csrf_token_of,
    make_user,
    new_client,
    notice_area,
    post_with_csrf,
    session_for,
    shared_password,
    signed_in_client,
    text,
)
from admin_support import make_admin, run_in_parallel
from audit.models import AuditLog
from items import rank
from items.models import Item, PriorityLevel
from items_support import (
    capture,
    capture_data,
    edit,
    edit_data,
    ensure_levels,
    hidden_version,
    make_item,
    snapshot,
    titles_in_order,
)
from privacy.service import anonymise
from sessions_app.models import Session
from sessions_app.store import SessionStore
from tracker.errors import conflict_messages
from tracker.messages import fill

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
    pytest.mark.urls("urls_accounts"),
]

LEVELS = ("Critical", "High", "Medium", "Low")
STATUSES = ("New", "In progress", "Ready for testing", "Completed")
SAVE_FAILED = re.compile(re.escape(text("msg.save_failed").split("{id}")[0]) + r"[0-9a-f]{12}")


@pytest.fixture(autouse=True)
def priority_levels(transactional_db: None) -> None:
    ensure_levels()


def client_for(user: User, **kwargs: Any) -> Any:
    return signed_in_client(user, raise_request_exception=False, **kwargs)


def reporter(prefix: str = "rep") -> User:
    return make_user("Reporter", prefix=prefix)


def triager(prefix: str = "tri") -> User:
    return make_user("Triager", prefix=prefix)


def audit_rows(action: str) -> list[AuditLog]:
    return list(AuditLog.objects.filter(action=action).order_by("id"))


def body_of(response: Any) -> str:
    return str(response.content.decode())


# --- TC-093 to TC-098, TC-276: capture (API-010) -------------------------------------------------


@pytest.mark.tc("TC-093")
def test_items_of_both_types_at_every_level_are_stored_and_listed() -> None:
    rep = reporter()
    client = client_for(rep)
    titles = []
    for item_type in ("requirement", "bug"):
        for level in ("Low", "Medium", "High", "Critical"):
            title = f"{item_type} at {level}"
            titles.append(title)
            response = capture(client, title=title, type=item_type, priority=level)
            assert response.status_code == 302, (item_type, level)
    assert Item.objects.count() == 8
    assert {
        (item.type, item.priority.name) for item in Item.objects.select_related("priority")
    } == {(t, lv) for t in ("requirement", "bug") for lv in LEVELS}
    listing = body_of(client.get("/"))
    assert all(title in listing for title in titles)


@pytest.mark.tc("TC-094")
@pytest.mark.parametrize(
    ("overrides", "label"),
    [
        ({"title": ""}, "Title"),
        ({"description": ""}, "Description"),
        ({"type": None}, "Type"),
        ({"priority": None}, "Priority"),
        ({"priority": "Urgent"}, "Priority"),
    ],
    ids=["no title", "no description", "no type", "no priority", "priority Urgent"],
)
def test_an_invalid_capture_names_the_field_and_stores_nothing(
    overrides: dict[str, Any], label: str
) -> None:
    client = client_for(reporter())
    entries = AuditLog.objects.count()
    response = capture(client, **{"title": "Kept title", **overrides})
    body = body_of(response)
    assert response.status_code == 200
    assert fill("msg.field_required", field=label) in body
    assert Item.objects.count() == 0 and AuditLog.objects.count() == entries
    if "title" not in overrides:
        assert 'value="Kept title"' in body  # the input is kept


@pytest.mark.tc("TC-095")
def test_the_capture_form_has_no_status_field_and_the_stored_item_is_new() -> None:
    client = client_for(reporter())
    form = body_of(client.get("/items/new"))
    for name in ("status", "rank", "level_rank", "reporter", "created", "version"):
        assert f'name="{name}"' not in form
    assert "checked" not in form  # no type preselected
    assert re.search(r'<option value="" selected>Choose a priority</option>', form)
    assert capture(client).status_code == 302
    assert Item.objects.get().status == "New"


@pytest.mark.tc("TC-096")
def test_reporter_created_date_and_status_come_from_the_server(clock: Any) -> None:
    rep, other = reporter("rep"), reporter("rep2")
    client = client_for(rep)
    response = capture(
        client,
        reporter=str(other.pk),
        created="2001-01-01",
        created_at="2001-01-01 00:00:00",
        status="Completed",
        version="99",
        level_rank="50",
        assignee=str(other.pk),
    )
    assert response.status_code == 302
    item = Item.objects.get()
    assert item.reporter_id == rep.pk and item.assignee_id is None
    assert item.created_at == clock.current and item.updated_at == clock.current
    assert (item.status, item.version, item.level_rank) == ("New", 1, 1)


@pytest.mark.tc("TC-097")
def test_bug_details_belong_to_type_bug_only() -> None:
    client = client_for(reporter())
    details = {
        "bug_steps": "Open the page.",
        "bug_expected": "It loads.",
        "bug_actual": "It crashes.",
    }
    # A bug with all three details: stored and shown.
    assert capture(client, title="Bug with details", type="bug", **details).status_code == 302
    full = Item.objects.get(title="Bug with details")
    assert (full.bug_steps, full.bug_expected, full.bug_actual) == tuple(details.values())
    page = body_of(client.get(f"/items/{full.pk}/"))
    assert all(value in page for value in details.values())

    # A bug with none: stored, the three blocks read "Not provided".
    assert capture(client, title="Bare bug", type="bug").status_code == 302
    bare = Item.objects.get(title="Bare bug")
    assert (bare.bug_steps, bare.bug_expected, bare.bug_actual) == (None, None, None)
    assert body_of(client.get(f"/items/{bare.pk}/")).count("Not provided") == 3

    # A requirement with bug details is refused, naming the three fields; nothing is stored.
    count, entries = Item.objects.count(), AuditLog.objects.count()
    refused = capture(client, title="Requirement with details", type="requirement", **details)
    body = body_of(refused)
    assert refused.status_code == 200
    labels = "Steps to reproduce, Expected behaviour, Actual behaviour"
    assert fill("msg.bug_only", fields=labels) in body
    assert all(value in body for value in details.values())  # the input is kept
    assert Item.objects.count() == count and AuditLog.objects.count() == entries

    # Editing a bug to type requirement while the details are filled: refused the same way.
    before = snapshot(full)
    changed = edit(client, full, type="requirement")
    assert changed.status_code == 200
    assert fill("msg.bug_only", fields=labels) in body_of(changed)
    assert all(value in body_of(changed) for value in details.values())
    assert snapshot(full) == before  # the type was not changed for the user, nothing cleared
    assert AuditLog.objects.count() == entries


@pytest.mark.tc("TC-098")
def test_every_limit_is_accepted_at_the_limit_and_refused_one_beyond() -> None:
    client = client_for(reporter())
    at_limit = capture(
        client,
        title="t" * 200,
        description="d" * 10_000,
        type="bug",
        bug_steps="s" * 5_000,
        bug_expected="e" * 5_000,
        bug_actual="a" * 5_000,
    )
    assert at_limit.status_code == 302
    stored = Item.objects.get()
    assert [len(v) for v in (stored.title, stored.description)] == [200, 10_000]
    assert [len(v) for v in (stored.bug_steps, stored.bug_expected, stored.bug_actual)] == [
        5_000,
        5_000,
        5_000,
    ]
    emoji = "\N{GRINNING FACE}" * 200  # four bytes each in utf8mb4
    assert capture(client, title=emoji).status_code == 302
    assert Item.objects.get(title=emoji).title == emoji

    count = Item.objects.count()
    for field, limit, label in [
        ("title", 200, "Title"),
        ("description", 10_000, "Description"),
        ("bug_steps", 5_000, "Steps to reproduce"),
        ("bug_expected", 5_000, "Expected behaviour"),
        ("bug_actual", 5_000, "Actual behaviour"),
    ]:
        response = capture(client, type="bug", **{field: "x" * (limit + 1)})
        assert response.status_code == 200, field
        assert fill("msg.field_too_long", field=label, n=limit) in body_of(response), field
        assert Item.objects.count() == count, field


@pytest.mark.tc("TC-276")
def test_capture_redirects_with_the_notice_that_shows_once() -> None:
    client = client_for(reporter())
    response = capture(client)
    item = Item.objects.get()
    assert response.status_code == 302
    assert response["Location"] == f"/items/{item.pk}/?notice=item_created"
    page = body_of(client.get(response["Location"]))
    assert page.count(text("msg.item_created")) == 1
    assert text("msg.item_created") in notice_area(page)


# --- TC-099, TC-130, TC-049: the item page (API-011) ----------------------------------------------


@pytest.mark.tc("TC-099")
def test_the_item_page_shows_the_rank_position_and_every_field() -> None:
    rep = reporter()
    items = [make_item(rep, priority="High", title=f"High {n}") for n in (1, 2, 3)]
    assert [item.level_rank for item in items] == [1, 2, 3]
    page = body_of(client_for(rep).get(f"/items/{items[2].pk}/"))
    assert '<dt class="col-sm-3">Rank position</dt><dd class="col-sm-9">3</dd>' in page
    for expected in (
        "High 3",
        "Requirement",
        "High",
        "New",
        rep.display_name,
        text("msg.no_assignee"),
        "A generated description.",
    ):
        assert expected in page
    created = items[2].created_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")
    assert "Created</dt>" in page and f"(UTC: {created})" in page
    assert "Updated</dt>" in page


@pytest.mark.tc("TC-130")
def test_an_item_without_assignee_or_attachments_says_so() -> None:
    rep = reporter()
    item = make_item(rep)
    page = body_of(client_for(rep).get(f"/items/{item.pk}/"))
    assert text("msg.no_assignee") in page and text("msg.no_attachments") in page


@pytest.mark.tc("TC-049")
def test_anonymised_people_show_as_placeholders_and_the_items_are_unchanged(
    settings: Any, tmp_path: Path
) -> None:
    settings.TRACKER_LEDGER_PATH = str(tmp_path / "anonymisations.jsonl")
    rep = make_user("Reporter", prefix="rep", is_enabled=False)
    other = reporter("other")
    tri = triager()
    reported = make_item(rep, title="Reported by REP")
    assigned = make_item(other, title="Assigned to REP", assignee=rep)
    before = [snapshot(reported), snapshot(assigned)]
    anonymise(rep, "operator")
    rep.refresh_from_db()
    placeholder = f"Anonymised user {rep.pk}"
    assert rep.display_name == placeholder and rep.anonymised

    client = client_for(tri)
    first = body_of(client.get(f"/items/{reported.pk}/"))
    assert f'<dt class="col-sm-3">Reporter</dt><dd class="col-sm-9">{placeholder}</dd>' in first
    second = body_of(client.get(f"/items/{assigned.pk}/"))
    assert (
        f'<dt class="col-sm-3">Assignee</dt><dd class="col-sm-9">{placeholder} (disabled)</dd>'
        in second
    )
    assert f"{placeholder} (disabled)" in body_of(client.get("/"))  # the list row too
    assert [snapshot(reported), snapshot(assigned)] == before  # version and updated date


def test_a_disabled_assignee_shows_the_name_with_disabled_and_a_disabled_reporter_the_name() -> (
    None
):
    gone = make_user("Reporter", prefix="gone", is_enabled=False)
    item = make_item(gone, assignee=gone)
    page = body_of(client_for(triager()).get(f"/items/{item.pk}/"))
    assert f'<dd class="col-sm-9">{gone.display_name}</dd>' in page
    assert f'<dd class="col-sm-9">{gone.display_name} (disabled)</dd>' in page


def test_dates_are_shown_as_time_elements_and_as_visible_utc_text() -> None:
    rep = reporter()
    moment = datetime(2025, 3, 4, 5, 6, 7, tzinfo=UTC)
    item = make_item(rep, created_at=moment)
    page = body_of(client_for(rep).get(f"/items/{item.pk}/"))
    assert '<time datetime="2025-03-04T05:06:07Z">2025-03-04 05:06:07</time>' in page
    assert "(UTC: 2025-03-04 05:06:07)" in page
    listing = body_of(client_for(rep).get("/"))
    assert '<time datetime="2025-03-04T05:06:07Z">2025-03-04 05:06:07</time>' in listing


def test_the_page_shows_a_read_only_note_to_a_user_with_no_panel_and_the_edit_link_to_others() -> (
    None
):
    rep, other, tri = reporter("rep"), reporter("other"), triager()
    mine = make_item(rep)
    page = body_of(client_for(rep).get(f"/items/{mine.pk}/"))
    assert f'href="/items/{mine.pk}/edit"' in page and text("msg.read_only") not in page
    foreign = body_of(client_for(other).get(f"/items/{mine.pk}/"))
    assert f'href="/items/{mine.pk}/edit"' not in foreign and text("msg.read_only") in foreign
    staff = body_of(client_for(tri).get(f"/items/{mine.pk}/"))
    assert f'href="/items/{mine.pk}/edit"' in staff and text("msg.read_only") not in staff
    started = make_item(rep, status="In progress")
    locked = body_of(client_for(rep).get(f"/items/{started.pk}/"))
    assert f'href="/items/{started.pk}/edit"' not in locked and text("msg.read_only") in locked


def test_titles_and_text_are_escaped_everywhere() -> None:
    rep = reporter()
    evil = '<script>alert("x")</script>'
    item = make_item(rep, title=evil, description=evil)
    client = client_for(rep)
    for path in ("/", f"/items/{item.pk}/", f"/items/{item.pk}/edit"):
        page = body_of(client.get(path))
        assert evil not in page, path
        assert escape(evil) in page, path


def test_an_unknown_item_is_a_404_and_an_anonymous_visitor_goes_to_the_login() -> None:
    client = client_for(reporter())
    for path in ("/items/999999/", "/items/999999/edit"):
        assert client.get(path).status_code == 404
    # D-17 / VD-17: the visitor sends a session cookie whose row is gone, so the reason is added
    anonymous = new_client()
    anonymous.cookies["__Host-sessionid"] = "stale" * 8
    for path in ("/", "/items/", "/items/new", "/items/1/", "/items/1/edit"):
        response = anonymous.get(path)
        assert response.status_code == 302, path
        assert response["Location"].startswith("/login?"), path
        hx = anonymous.get(path, HTTP_HX_REQUEST="true")
        assert hx.status_code == 401 and hx["HX-Redirect"].startswith("/login?"), path


def test_a_first_visit_to_the_start_page_goes_to_the_plain_login() -> None:
    """D-17 / VD-17: no cookie, and the start page is "/", so neither next nor reason."""
    first = new_client()
    response = first.get("/")
    assert (response.status_code, response["Location"]) == (302, "/login")
    hx = first.get("/", HTTP_HX_REQUEST="true")
    assert (hx.status_code, hx["HX-Redirect"]) == (401, "/login")


def test_wrong_methods_are_405() -> None:
    rep = reporter()
    client = client_for(rep)
    item = make_item(rep)
    assert client.post("/items/", {}).status_code == 405
    assert client.post(f"/items/{item.pk}/", {}).status_code == 405
    assert client.put("/items/new").status_code == 405
    assert client.delete(f"/items/{item.pk}/edit").status_code == 405


# --- TC-101 to TC-105: the list (API-009) ---------------------------------------------------------


@pytest.mark.tc("TC-101")
def test_the_list_is_ordered_by_priority_then_rank() -> None:
    rep = reporter()
    created = []
    # Created in a mixed order; every level gets several ranks.
    for level in ("Low", "Critical", "Medium", "High", "Low", "Critical", "High", "Medium", "Low"):
        created.append(make_item(rep, priority=level, title=f"{level}-{len(created)}"))
    page = body_of(client_for(rep).get("/"))
    expected = sorted(created, key=lambda item: (item.priority_id, item.level_rank))
    titles = [item.title for item in created]
    assert titles_in_order(page, titles) == [item.title for item in expected]
    assert [item.priority.name for item in expected[:2]] == ["Critical", "Critical"]


@pytest.mark.tc("TC-102")
def test_the_status_filter_lists_only_that_status_in_list_order() -> None:
    rep = reporter()
    wanted = {status: [] for status in STATUSES}
    for status in STATUSES:
        for level in ("Low", "High"):
            wanted[status].append(
                make_item(rep, status=status, priority=level, title=f"{status}/{level}")
            )
    client = client_for(rep)
    for status in STATUSES:
        page = body_of(client.get("/", {"status": status}))
        for other, items in wanted.items():
            for item in items:
                assert (item.title in page) == (other == status), (status, item.title)
        ordered = titles_in_order(page, [item.title for item in wanted[status]])
        assert ordered == [f"{status}/High", f"{status}/Low"]  # High before Low


@pytest.mark.tc("TC-103")
def test_the_type_filter_lists_only_that_type_in_list_order() -> None:
    rep = reporter()
    made = {
        (item_type, level): make_item(
            rep, type=item_type, priority=level, title=f"{item_type}/{level}"
        )
        for item_type in ("requirement", "bug")
        for level in ("Medium", "Critical")
    }
    client = client_for(rep)
    for item_type in ("requirement", "bug"):
        page = body_of(client.get("/items/", {"type": item_type}))
        for (kind, _), item in made.items():
            assert (item.title in page) == (kind == item_type)
        assert titles_in_order(page, [f"{item_type}/Medium", f"{item_type}/Critical"]) == [
            f"{item_type}/Critical",
            f"{item_type}/Medium",
        ]


@pytest.mark.tc("TC-104")
def test_an_empty_list_says_so() -> None:
    page = client_for(reporter()).get("/")
    assert page.status_code == 200
    assert text("msg.list_empty") in body_of(page)
    assert "<table" not in body_of(page)


@pytest.mark.tc("TC-105")
def test_an_empty_filter_result_says_so_and_keeps_the_filter_controls() -> None:
    rep = reporter()
    make_item(rep, status="New")
    page = body_of(client_for(rep).get("/", {"status": "Completed"}))
    assert text("msg.filter_empty") in page
    assert 'name="status"' in page and 'name="type"' in page and "Apply filter" in page
    assert "<table" not in page


def test_filters_combine_and_an_empty_value_means_all() -> None:
    rep = reporter()
    hit = make_item(rep, type="bug", status="In progress", title="the hit")
    make_item(rep, type="bug", status="New", title="wrong status")
    make_item(rep, type="requirement", status="In progress", title="wrong type")
    client = client_for(rep)
    page = body_of(client.get("/", {"status": "In progress", "type": "bug"}))
    assert hit.title in page and "wrong status" not in page and "wrong type" not in page
    everything = body_of(client.get("/?status=&type="))
    assert all(title in everything for title in (hit.title, "wrong status", "wrong type"))


@pytest.mark.parametrize(
    "query",
    ["status=Done", "status=new", "type=task", "type=BUG", "status=New&status=Completed"],
)
def test_an_invalid_filter_value_is_a_400(query: str) -> None:
    client = client_for(reporter())
    assert client.get(f"/?{query}").status_code == 400
    hx = client.get(f"/?{query}", HTTP_HX_REQUEST="true")
    assert hx.status_code == 400 and hx["X-Error-Fragment"] == "1"


def test_the_move_column_is_for_staff_and_hidden_while_a_filter_is_active() -> None:
    rep, tri = reporter(), triager()
    make_item(rep, type="bug")
    move = '<th scope="col">Move</th>'
    staff = client_for(tri)
    assert move in body_of(staff.get("/"))
    assert move not in body_of(staff.get("/", {"status": "New"}))
    assert move not in body_of(staff.get("/", {"type": "bug"}))
    assert move in body_of(staff.get("/", {"status": "", "type": ""}))  # no filter is set
    assert move not in body_of(client_for(rep).get("/"))
    assert move not in body_of(client_for(tri).get("/", {"status": "Completed"}))


def test_the_list_is_one_query_for_the_items_and_the_htmx_answer_is_the_table_fragment() -> None:
    rep = reporter()
    for n in range(6):
        make_item(rep, priority=LEVELS[n % 4], assignee=rep if n % 2 else None)
    client = client_for(rep)
    with CaptureQueriesContext(connection) as queries:
        page = client.get("/")
    item_reads = [q["sql"] for q in queries if "FROM `item`" in q["sql"]]
    assert page.status_code == 200 and len(item_reads) == 1
    fragment = client.get("/", {"status": "New"}, HTTP_HX_REQUEST="true")
    body = body_of(fragment)
    assert fragment.status_code == 200 and "<html" not in body
    assert 'id="item-list"' in body and 'id="notice-area"' in body and "<table" in body
    assert "<html" in body_of(client.get("/"))


def test_the_notice_of_the_list_shows_once_in_the_notice_element() -> None:
    client = client_for(reporter())
    page = body_of(client.get("/?notice=others_ended"))
    assert page.count(text("msg.others_ended")) == 1
    assert text("msg.others_ended") in notice_area(page)
    assert text("msg.others_ended") not in body_of(client.get("/?notice=bogus"))


# --- TC-122 to TC-125, TC-277, TC-129, TC-069: edit (API-012) ---------------------------------


@pytest.mark.tc("TC-122", "TC-076")
def test_a_reporter_edits_an_own_new_item_and_not_an_item_in_progress() -> None:
    rep = reporter()
    new = make_item(rep, status="New", type="bug", title="own new")
    started = make_item(rep, status="In progress", type="bug", title="own started")
    client = client_for(rep)
    changes = {
        "title": "edited title",
        "description": "edited description",
        "bug_steps": "edited steps",
        "bug_expected": "edited expected",
        "bug_actual": "edited actual",
    }
    saved = edit(client, new, **changes)
    assert saved.status_code == 302
    fresh = Item.objects.get(pk=new.pk)
    assert (fresh.title, fresh.description, fresh.bug_steps) == (
        "edited title",
        "edited description",
        "edited steps",
    )
    assert fresh.version == 2
    # The type is editable too: a bug becomes a requirement once its details are cleared.
    cleared = edit(client, fresh, type="requirement", bug_steps="", bug_expected="", bug_actual="")
    assert cleared.status_code == 302
    assert Item.objects.get(pk=new.pk).type == "requirement"

    before = snapshot(started)
    entries = AuditLog.objects.count()
    refused = edit(client, started, **changes)
    assert refused.status_code == 403
    assert snapshot(started) == before
    assert [(e.actor_user_id, e.target_type, e.target_id) for e in audit_rows("access_denied")] == [
        (rep.pk, "item", started.pk)
    ]
    assert AuditLog.objects.count() == entries + 1
    assert client.get(f"/items/{started.pk}/edit").status_code == 403


@pytest.mark.tc("TC-123")
def test_a_triager_and_an_admin_edit_every_field_of_any_item_in_any_status() -> None:
    rep = reporter()
    for role_user in (triager(), make_admin()):
        client = client_for(role_user)
        for status in STATUSES:
            item = make_item(rep, status=status, type="bug", title=f"{status} by {role_user.role}")
            tag = f"{role_user.role}-{status}"
            response = edit(
                client,
                item,
                title=f"title {tag}",
                description=f"description {tag}",
                type="bug",
                bug_steps=f"steps {tag}",
                bug_expected=f"expected {tag}",
                bug_actual=f"actual {tag}",
            )
            assert response.status_code == 302, tag
            fresh = Item.objects.get(pk=item.pk)
            assert (fresh.title, fresh.description) == (f"title {tag}", f"description {tag}")
            assert (fresh.bug_steps, fresh.bug_expected, fresh.bug_actual) == (
                f"steps {tag}",
                f"expected {tag}",
                f"actual {tag}",
            )
            assert fresh.status == status  # an edit never moves the status


@pytest.mark.tc("TC-124")
def test_the_assignee_edits_description_and_bug_details_only_and_not_a_completed_item() -> None:
    rep, asg = reporter("rep"), reporter("asg")
    started = make_item(
        rep, status="In progress", type="bug", assignee=asg, title="keep this title"
    )
    done = make_item(rep, status="Completed", type="bug", assignee=asg, title="completed item")
    client = client_for(asg)
    form = body_of(client.get(f"/items/{started.pk}/edit"))
    assert 'name="description"' in form and 'name="bug_steps"' in form
    assert 'name="title"' not in form and 'name="type"' not in form  # shown as text

    saved = edit(
        client,
        started,
        title="a changed title",
        type="requirement",
        description="assignee description",
        bug_steps="assignee steps",
        bug_expected="assignee expected",
        bug_actual="assignee actual",
    )
    assert saved.status_code == 302
    fresh = Item.objects.get(pk=started.pk)
    assert fresh.title == "keep this title" and fresh.type == "bug"  # ignored, not stored
    assert (fresh.description, fresh.bug_steps) == ("assignee description", "assignee steps")
    assert [e.detail for e in audit_rows("item_edit")] == [
        "description,bug_steps,bug_expected,bug_actual"
    ]

    before = snapshot(done)
    assert edit(client, done, description="not allowed").status_code == 403
    assert snapshot(done) == before
    assert client.get(f"/items/{done.pk}/edit").status_code == 403


@pytest.mark.tc("TC-125")
def test_a_stale_edit_answers_200_with_both_values_and_the_resubmit_succeeds() -> None:
    rep = reporter()
    item = make_item(rep, title="original title", description="original description")
    tri, adm = triager(), make_admin()
    tri_client, adm_client = client_for(tri), client_for(adm)
    tri_page = body_of(tri_client.get(f"/items/{item.pk}/edit"))
    adm_page = body_of(adm_client.get(f"/items/{item.pk}/edit"))
    assert hidden_version(tri_page) == hidden_version(adm_page) == "1"

    first = tri_client.post(
        f"/items/{item.pk}/edit", edit_data(item, title="title by the triager", version="1")
    )
    assert first.status_code == 302
    entries = AuditLog.objects.count()

    stale = adm_client.post(
        f"/items/{item.pk}/edit",
        edit_data(item, description="description by the admin", version="1"),
    )
    body = body_of(stale)
    assert stale.status_code == 200  # not 409
    assert conflict_messages["stale"] in notice_area(body)
    assert "description by the admin" in body  # the submitted value stays in the field
    assert "title by the triager" in body  # the current server value, beside the form
    assert "Current value:" in body
    assert hidden_version(body) == "2"
    stored = Item.objects.get(pk=item.pk)
    assert (stored.title, stored.description, stored.version) == (
        "title by the triager",
        "original description",
        2,
    )
    assert AuditLog.objects.count() == entries  # no entry for the refused save

    resubmit = adm_client.post(
        f"/items/{item.pk}/edit",
        edit_data(
            item, title="title by the triager", description="description by the admin", version="2"
        ),
    )
    assert resubmit.status_code == 302
    stored = Item.objects.get(pk=item.pk)
    assert (stored.title, stored.description, stored.version) == (
        "title by the triager",
        "description by the admin",
        3,
    )


@pytest.mark.tc("TC-277")
def test_edit_redirects_with_the_notice_that_shows_once() -> None:
    item = make_item(reporter())
    client = client_for(triager())
    response = edit(client, item, title="saved title")
    assert response.status_code == 302
    assert response["Location"] == f"/items/{item.pk}/?notice=item_saved"
    page = body_of(client.get(response["Location"]))
    assert page.count(text("msg.item_saved")) == 1
    assert text("msg.item_saved") in notice_area(page)


@pytest.mark.tc("TC-129")
def test_a_database_error_at_the_end_of_a_save_shows_save_failed_and_stores_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tri = triager()
    item = make_item(tri, title="before the error")
    client = client_for(tri)
    before, entries, items = snapshot(item), AuditLog.objects.count(), Item.objects.count()

    def forced(*args: Any, **kwargs: Any) -> None:
        raise DatabaseError("forced failure of the audit insert")

    with monkeypatch.context() as patched:
        patched.setattr(audit, "record", forced)
        capture_response = capture(client, title="typed title")
        edit_response = edit(client, item, title="edited title", description="edited description")

    for response, kept in ((capture_response, "typed title"), (edit_response, "edited title")):
        body = body_of(response)
        assert response.status_code == 500
        assert SAVE_FAILED.search(body) is not None
        assert f'value="{kept}"' in body  # the form still holds the input
    assert "edited description" in body_of(edit_response)
    assert hidden_version(body_of(edit_response)) == "1"
    assert Item.objects.count() == items and snapshot(item) == before
    assert AuditLog.objects.count() == entries


@pytest.mark.tc("TC-069")
def test_an_expired_session_redirects_to_the_login_and_the_user_returns_to_the_stored_values() -> (
    None
):
    tri = triager()
    item = make_item(tri, title="stored title")
    key = session_for(tri)
    client = signed_in_client(
        tri, key=key, raise_request_exception=False, enforce_csrf_checks=True
    )  # CSRF checks on: the expired session also loses the CSRF secret (CD-06)
    assert client.get(f"/items/{item.pk}/edit").status_code == 200
    Session.objects.filter(session_key=key).delete()  # the session has expired
    before = snapshot(item)
    page_url = f"https://testserver/items/{item.pk}/edit"
    data = edit_data(item, title="typed after expiry")

    browser = client.post(f"/items/{item.pk}/edit", data, HTTP_REFERER=page_url)
    htmx = client.post(
        f"/items/{item.pk}/edit", data, HTTP_HX_REQUEST="true", HTTP_HX_CURRENT_URL=page_url
    )
    assert browser.status_code == 302 and htmx.status_code == 401
    location = browser["Location"]
    assert htmx["HX-Redirect"] == location
    query = parse_qs(urlsplit(location).query)
    assert urlsplit(location).path == "/login"
    assert query == {"reason": ["session_expired"], "next": [f"/items/{item.pk}/edit"]}
    assert snapshot(item) == before
    assert AuditLog.objects.count() == 0  # an unauthenticated refusal writes no entry

    fresh = new_client()
    login_page = body_of(fresh.get(location))
    assert text("msg.session_expired") in login_page
    signed = fresh.post(
        "/login",
        {"login_name": tri.login_name, "password": shared_password(), "next": query["next"][0]},
    )
    assert (signed.status_code, signed["Location"]) == (302, f"/items/{item.pk}/edit")
    assert 'value="stored title"' in body_of(fresh.get(signed["Location"]))
    assert "stored title" in body_of(fresh.get(f"/items/{item.pk}/"))


def test_an_expired_session_on_an_htmx_post_with_csrf_checks_gets_401_and_the_login_location() -> (
    None
):
    tri = triager()
    item = make_item(tri, title="htmx stored")
    key = session_for(tri)
    client = signed_in_client(tri, key=key, raise_request_exception=False, enforce_csrf_checks=True)
    Session.objects.filter(session_key=key).delete()
    before = snapshot(item)
    response = client.post(
        f"/items/{item.pk}/edit",
        edit_data(item, title="typed after expiry"),
        HTTP_HX_REQUEST="true",
        HTTP_HX_CURRENT_URL=f"https://testserver/items/{item.pk}/edit",
    )
    assert response.status_code == 401
    assert response["HX-Redirect"] == (
        f"/login?next=%2Fitems%2F{item.pk}%2Fedit&reason=session_expired"
    )
    assert snapshot(item) == before and AuditLog.objects.count() == 0


def test_a_signed_in_user_posting_with_a_wrong_csrf_token_still_gets_403_and_changes_nothing() -> (
    None
):
    tri = triager()
    item = make_item(tri, title="csrf kept")
    client = client_for(tri, enforce_csrf_checks=True)
    before, items, entries = snapshot(item), Item.objects.count(), AuditLog.objects.count()
    wrong = {"csrfmiddlewaretoken": "wrong" * 13}
    edit_response = client.post(
        f"/items/{item.pk}/edit",
        {**edit_data(item, title="csrf changed"), **wrong},
        HTTP_ORIGIN="https://testserver",
    )
    htmx_response = client.post(
        "/items/new",
        {**capture_data(), **wrong},
        HTTP_ORIGIN="https://testserver",
        HTTP_HX_REQUEST="true",
    )
    assert (edit_response.status_code, htmx_response.status_code) == (403, 403)
    assert "Location" not in edit_response and "HX-Redirect" not in htmx_response
    assert snapshot(item) == before and Item.objects.count() == items
    assert AuditLog.objects.count() == entries


def test_a_login_post_without_a_csrf_token_still_gets_403_not_a_redirect() -> None:
    tri = triager()
    client = new_client(raise_request_exception=False, enforce_csrf_checks=True)
    for path in ("/login", "/login/code", "/logout"):
        response = client.post(path, {"login_name": tri.login_name, "password": shared_password()})
        assert response.status_code == 403, path
        assert "Location" not in response, path


def test_next_after_an_expired_session_only_comes_through_safe_next() -> None:
    tri = triager()
    item = make_item(tri, title="next kept")
    # D-17 / VD-17: the browser sends a session cookie whose row is gone (the expired case)
    client = new_client(raise_request_exception=False, enforce_csrf_checks=True)
    client.cookies["__Host-sessionid"] = "stale" * 8
    path = f"/items/{item.pk}/edit"
    for source in (
        "https://testserver//evil.example/x",
        "https://testserver/no/such/route",
        "https://testserver/login",
    ):
        response = client.post(path, edit_data(item), HTTP_REFERER=source)
        assert response.status_code == 302, source
        assert response["Location"] == "/login?reason=session_expired", source
    # an unknown route is never routed, so CSRF does not run and it stays a 404
    assert client.post("/no/such/route", {}).status_code == 404


@pytest.mark.tc("TC-069")
def test_a_first_visit_without_a_session_cookie_is_sent_to_the_login_without_the_reason() -> None:
    """D-17 / VD-17 (REQ-057): no cookie means no session-expired message, browser and HTMX."""
    item = make_item(triager(), title="first visit")
    client = new_client(raise_request_exception=False)
    browser = client.get("/items/")
    htmx = client.get(f"/items/{item.pk}/", HTTP_HX_REQUEST="true")
    assert (browser.status_code, browser["Location"]) == (302, "/login?next=%2Fitems%2F")
    assert htmx.status_code == 401
    assert htmx["HX-Redirect"] == f"/login?next=%2Fitems%2F{item.pk}%2F"
    assert "__Host-sessionid" not in browser.cookies and "__Host-sessionid" not in htmx.cookies
    assert text("msg.session_expired") not in body_of(new_client().get(browser["Location"]))


@pytest.mark.tc("TC-069")
def test_a_live_anonymous_session_is_sent_to_the_login_without_the_reason() -> None:
    """D-17 / VD-17: the login page creates a live anonymous session; it is not an expiry."""
    client = new_client(raise_request_exception=False)
    assert client.get("/login").status_code == 200
    assert "__Host-sessionid" in client.cookies
    response = client.get("/items/")
    assert (response.status_code, response["Location"]) == (302, "/login?next=%2Fitems%2F")
    htmx = client.get("/items/", HTTP_HX_REQUEST="true")
    assert (htmx.status_code, htmx["HX-Redirect"]) == (401, "/login?next=%2Fitems%2F")


@pytest.mark.tc("TC-069")
def test_a_stale_session_cookie_is_sent_to_the_login_with_the_reason() -> None:
    """D-17 / VD-17: a key with no row, and a row whose expire_date has passed."""
    tri = triager()
    expired_key = session_for(tri)
    Session.objects.filter(session_key=expired_key).update(
        expire_date=datetime.now(UTC) - timedelta(seconds=1)
    )
    for key in ("unknown" * 5, expired_key):
        client = new_client(raise_request_exception=False)
        client.cookies["__Host-sessionid"] = key
        response = client.get("/items/")
        assert response["Location"] == "/login?next=%2Fitems%2F&reason=session_expired", key
        htmx = client.get("/items/", HTTP_HX_REQUEST="true")
        assert htmx["HX-Redirect"] == "/login?next=%2Fitems%2F&reason=session_expired", key


@pytest.mark.tc("TC-069")
def test_a_signed_in_session_past_the_idle_limit_is_sent_to_the_login_with_the_reason() -> None:
    """D-17 / VD-17: 30 minutes idle (SESSION_COOKIE_AGE) ended the signed-in session."""
    tri = triager()
    key = session_for(tri)
    client = signed_in_client(tri, key=key, raise_request_exception=False)
    assert client.get("/items/").status_code == 200
    Session.objects.filter(session_key=key).update(
        expire_date=datetime.now(UTC) - timedelta(minutes=1)
    )
    response = client.get("/items/")
    assert response["Location"] == "/login?next=%2Fitems%2F&reason=session_expired"


@pytest.mark.tc("TC-069")
def test_a_session_past_the_absolute_timeout_is_sent_to_the_login_with_the_reason() -> None:
    """D-17 / VD-17: the middleware flushes the session in the same request; the cookie was sent."""
    tri = triager()
    key = session_for(tri)
    stored = Session.objects.get(session_key=key)
    data = SessionStore().decode(stored.session_data)
    data["login_at"] = int(time.time()) - 12 * 3600 - 60
    Session.objects.filter(session_key=key).update(session_data=SessionStore().encode(data))
    client = signed_in_client(tri, key=key, raise_request_exception=False)
    response = client.get("/items/")
    assert response["Location"] == "/login?next=%2Fitems%2F&reason=session_expired"
    assert not Session.objects.filter(session_key=key).exists()


def test_the_edit_form_shows_the_stored_values_and_the_hidden_version() -> None:
    item = make_item(triager(), title="stored", type="bug", bug_steps="s1")
    page = body_of(client_for(triager("tri2")).get(f"/items/{item.pk}/edit"))
    assert 'value="stored"' in page and "s1</textarea>" in page
    assert f'<form method="post" action="/items/{item.pk}/edit"' in page
    assert hidden_version(page) == "1"
    assert 'value="bug" checked' in page and 'value="requirement" checked' not in page


def test_a_missing_or_malformed_version_is_a_400_and_changes_nothing() -> None:
    item = make_item(triager())
    client = client_for(triager("tri2"))
    before = snapshot(item)
    for version in (None, "", "abc", "-1", "1.5", " 1", "99999999999", "١"):
        response = edit(client, item, title="changed", version=version)
        assert response.status_code == 400, repr(version)
    assert snapshot(item) == before and audit_rows("item_edit") == []


def test_an_invalid_edit_is_a_200_with_the_input_kept_and_wins_over_a_stale_version() -> None:
    item = make_item(triager(), title="kept title")
    client = client_for(triager("tri2"))
    before = snapshot(item)
    response = edit(client, item, title="", description="typed description", version="7")
    body = body_of(response)
    assert response.status_code == 200
    assert fill("msg.field_required", field="Title") in body
    assert "typed description" in body and conflict_messages["stale"] not in body
    assert hidden_version(body) == "7"
    assert snapshot(item) == before
    too_long = edit(client, item, title="x" * 201)
    assert fill("msg.field_too_long", field="Title", n=200) in body_of(too_long)


def test_a_forged_higher_version_is_stale_too() -> None:
    item = make_item(triager())
    client = client_for(triager("tri2"))
    response = edit(client, item, title="changed", version="5")
    assert response.status_code == 200 and conflict_messages["stale"] in body_of(response)
    assert hidden_version(body_of(response)) == "1"
    assert Item.objects.get(pk=item.pk).title == item.title


def test_an_edit_without_a_change_saves_nothing_and_still_redirects() -> None:
    item = make_item(triager())
    client = client_for(triager("tri2"))
    before = snapshot(item)
    response = edit(client, item)
    assert response.status_code == 302 and response["Location"].endswith("notice=item_saved")
    assert snapshot(item) == before and audit_rows("item_edit") == []


@pytest.mark.tc("TC-158")
def test_an_edit_writes_one_audit_entry_with_the_changed_field_names_and_no_values() -> None:
    item = make_item(reporter(), title="old title", description="old description")
    tri = triager()
    assert (
        edit(client_for(tri), item, title="new title", description="new description").status_code
        == 302
    )
    entries = audit_rows("item_edit")
    assert len(entries) == 1
    entry = entries[0]
    assert (entry.actor_type, entry.actor_user_id, entry.target_type, entry.target_id) == (
        "user",
        tri.pk,
        "item",
        item.pk,
    )
    assert (entry.outcome, entry.detail) == ("success", "title,description")
    stored = Item.objects.get(pk=item.pk)
    assert stored.version == 2 and stored.updated_at >= item.updated_at


def test_updated_date_and_version_change_only_for_a_saved_edit(clock: Any) -> None:
    item = make_item(reporter())
    client = client_for(triager())
    clock.advance(minutes=5)
    assert client.get(f"/items/{item.pk}/").status_code == 200
    assert snapshot(item)["updated_at"] == item.updated_at  # viewing changes nothing
    edit(client, item, title="saved")
    stored = Item.objects.get(pk=item.pk)
    assert stored.updated_at == clock.current and stored.created_at == item.created_at


def test_bug_details_are_cleared_by_clearing_the_fields_and_the_type_change_then_works() -> None:
    item = make_item(triager(), type="bug", bug_steps="a", bug_expected="b", bug_actual="c")
    client = client_for(triager("tri2"))
    response = edit(client, item, type="requirement", bug_steps="", bug_expected="", bug_actual="")
    assert response.status_code == 302
    stored = Item.objects.get(pk=item.pk)
    assert (stored.type, stored.bug_steps, stored.bug_expected, stored.bug_actual) == (
        "requirement",
        None,
        None,
        None,
    )
    assert audit_rows("item_edit")[0].detail == "type,bug_steps,bug_expected,bug_actual"


def test_the_assignee_cannot_add_bug_details_to_a_requirement() -> None:
    rep, asg = reporter(), reporter("asg")
    item = make_item(rep, status="In progress", type="requirement", assignee=asg)
    response = edit(client_for(asg), item, bug_steps="steps for a requirement")
    assert response.status_code == 200
    assert fill("msg.bug_only", fields="Steps to reproduce") in body_of(response)
    assert Item.objects.get(pk=item.pk).bug_steps is None


@pytest.mark.tc("TC-076")
def test_a_reporter_cannot_edit_the_item_of_another_reporter() -> None:
    owner, other = reporter("owner"), reporter("other")
    item = make_item(owner, title="not yours")
    client = client_for(other)
    before = snapshot(item)
    assert client.get(f"/items/{item.pk}/edit").status_code == 403
    assert edit(client, item, title="stolen").status_code == 403
    assert snapshot(item) == before


# --- capture: audit, ranks, concurrency, CSRF --------------------------------------------------


@pytest.mark.tc("TC-158")
def test_capture_writes_one_item_create_entry_with_no_detail_and_ranks_stay_one_to_n() -> None:
    rep = reporter()
    client = client_for(rep)
    for n in range(4):
        assert capture(client, priority="High", title=f"high {n}").status_code == 302
    assert capture(client, priority="Low", title="only low").status_code == 302
    assert [i.level_rank for i in Item.objects.filter(priority_id=2).order_by("level_rank")] == [
        1,
        2,
        3,
        4,
    ]
    assert Item.objects.get(title="only low").level_rank == 1
    entries = audit_rows("item_create")
    assert len(entries) == 5
    first = entries[0]
    assert (first.actor_user_id, first.target_type, first.outcome, first.detail) == (
        rep.pk,
        "item",
        "success",
        None,
    )
    assert {e.target_id for e in entries} == set(Item.objects.values_list("pk", flat=True))


def test_concurrent_captures_into_one_level_get_the_ranks_one_to_n() -> None:
    rep = reporter()
    clients = [client_for(rep) for _ in range(6)]

    def job(client: Any = None) -> int:
        return int(capture(client, priority="High").status_code)

    statuses = run_in_parallel([lambda c=c: job(c) for c in clients])
    assert statuses == [302] * 6
    ranks = sorted(Item.objects.filter(priority_id=2).values_list("level_rank", flat=True))
    assert ranks == [1, 2, 3, 4, 5, 6]
    assert len(audit_rows("item_create")) == 6


def test_one_deadlock_is_retried_once_and_other_errors_are_not() -> None:
    calls: list[int] = []

    def deadlock_once() -> str:
        calls.append(1)
        if len(calls) == 1:
            raise rank.OperationalError(rank.DEADLOCK, "Deadlock found")
        return "done"

    assert rank.run_with_one_retry(deadlock_once) == "done" and len(calls) == 2

    calls.clear()

    def always_deadlock() -> str:
        calls.append(1)
        raise rank.OperationalError(rank.DEADLOCK, "Deadlock found")

    with pytest.raises(rank.OperationalError):
        rank.run_with_one_retry(always_deadlock)
    assert len(calls) == 2

    calls.clear()

    def other_error() -> str:
        calls.append(1)
        raise rank.OperationalError(2013, "Lost connection")

    with pytest.raises(rank.OperationalError):
        rank.run_with_one_retry(other_error)
    assert len(calls) == 1


def test_capture_fails_closed_when_a_level_row_is_missing() -> None:
    PriorityLevel.objects.filter(pk=2).delete()
    client = client_for(reporter())
    response = capture(client, priority="High")
    assert response.status_code == 500  # no lock row, no item: never a rank without the lock
    assert Item.objects.count() == 0


def test_posts_without_a_csrf_token_are_refused_and_change_nothing() -> None:
    """The control that the ``{% csrf_token %}`` markers of the capture and edit form stand for."""
    tri = triager()
    item = make_item(tri, title="csrf item")
    client = client_for(tri, enforce_csrf_checks=True)
    refused_capture = client.post("/items/new", capture_data())
    refused_edit = client.post(f"/items/{item.pk}/edit", edit_data(item, title="csrf changed"))
    assert (refused_capture.status_code, refused_edit.status_code) == (403, 403)
    assert Item.objects.count() == 1 and Item.objects.get().title == "csrf item"
    token = csrf_token_of(body_of(client.get("/items/new")))
    accepted = post_with_csrf(client, "/items/new", token, capture_data())
    assert accepted.status_code == 302
    edit_token = csrf_token_of(body_of(client.get(f"/items/{item.pk}/edit")))
    saved = post_with_csrf(
        client, f"/items/{item.pk}/edit", edit_token, edit_data(item, title="csrf saved")
    )
    assert saved.status_code == 302 and Item.objects.get(pk=item.pk).title == "csrf saved"


def test_the_navigation_offers_items_and_capture_item_to_a_signed_in_user() -> None:
    page = body_of(client_for(reporter()).get("/"))
    assert 'href="/items/">Items</a>' in page and 'href="/items/new">Capture item</a>' in page
    assert "Users</a>" not in page
