"""INC-08 tests: item status, priority and assignee (API-013 to API-015; MOD-006, DAT-003, DAT-004).

TC-044, TC-052 to TC-054, TC-106, TC-107, TC-115 to TC-121, TC-261, TC-262, TC-267, TC-278, TC-310,
TC-311, TC-315, TC-345, TC-347 and TC-348 are the planned cases; the other tests have no TC and
check what INC-08 builds around them (the order of the checks, the version rules, the audit
entries, rank compaction, the action area, CSRF). They need MariaDB, so they run in CI (CD-01) and
are deselected locally with ``-m "not db"``. Every value is generated. ``urls_accounts`` is the real
URL configuration plus one test route.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from django.db import DatabaseError

import audit
from accounts.models import User
from accounts_support import (
    csrf_token_of,
    make_user,
    notice_area,
    post_with_csrf,
    signed_in_client,
    text,
)
from admin_support import make_admin, run_in_parallel
from audit.models import AuditLog
from items import rank, service
from items.models import Item, PriorityLevel
from items_support import ensure_levels, make_item, snapshot
from privacy.service import anonymise
from tracker.errors import MESSAGES, conflict_messages
from tracker.messages import fill

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
    pytest.mark.urls("urls_accounts"),
]

HX = {"HTTP_HX_REQUEST": "true"}
STATUSES = ("New", "In progress", "Ready for testing", "Completed")
TRANSITION_REFUSED = text("msg.transition_refused")
ASSIGNEE_INVALID = text("msg.assignee_invalid")
ERR_400 = MESSAGES["msg.err_400"]
ERROR_ID = re.compile(r"Error ID: [0-9a-f]{12}")


@pytest.fixture(autouse=True)
def priority_levels(transactional_db: None) -> None:
    ensure_levels()


def client_for(user: User, **kwargs: Any) -> Any:
    return signed_in_client(user, raise_request_exception=False, **kwargs)


def reporter(prefix: str = "rep") -> User:
    return make_user("Reporter", prefix=prefix)


def triager(prefix: str = "tri") -> User:
    return make_user("Triager", prefix=prefix)


def body_of(response: Any) -> str:
    return str(response.content.decode())


def audit_rows(action: str) -> list[AuditLog]:
    return list(AuditLog.objects.filter(action=action).order_by("id"))


def move(client: Any, item: Item, to: str | None, version: Any = None, **extra: Any) -> Any:
    """POST API-013 with the stored version unless one is given; ``to`` None leaves it out."""
    current = Item.objects.get(pk=item.pk).version if version is None else version
    data = {"to": to, "version": current}
    return client.post(
        f"/items/{item.pk}/status", {k: v for k, v in data.items() if v is not None}, **extra
    )


def set_priority(
    client: Any, item: Item, priority: str | None, version: Any = None, **extra: Any
) -> Any:
    current = Item.objects.get(pk=item.pk).version if version is None else version
    data = {"priority": priority, "version": current}
    return client.post(
        f"/items/{item.pk}/priority", {k: v for k, v in data.items() if v is not None}, **extra
    )


def set_assignee(client: Any, item: Item, assignee: Any, version: Any = None, **extra: Any) -> Any:
    """POST API-015; ``assignee`` None leaves the key out, an empty string clears."""
    current = Item.objects.get(pk=item.pk).version if version is None else version
    data = {"assignee": assignee, "version": current}
    return client.post(
        f"/items/{item.pk}/assignee", {k: v for k, v in data.items() if v is not None}, **extra
    )


def stored(item: Item) -> Item:
    return Item.objects.select_related("priority", "assignee").get(pk=item.pk)


def level_ranks(priority_id: int) -> list[tuple[str, int]]:
    rows = Item.objects.filter(priority_id=priority_id).order_by("level_rank")
    return [(row.title, row.level_rank) for row in rows]


def hidden_versions(body: str) -> set[str]:
    return set(re.findall(r'name="version" value="([0-9]+)"', body))


# --- TC-115 to TC-120: the allowed moves (API-013) ----------------------------------------------


@pytest.mark.tc("TC-115")
def test_a_triager_and_an_admin_move_a_new_item_to_in_progress() -> None:
    rep = reporter()
    first, second = make_item(rep), make_item(rep)
    assert move(client_for(triager()), first, "In progress").status_code == 302
    assert move(client_for(make_admin()), second, "In progress").status_code == 302
    assert stored(first).status == stored(second).status == "In progress"
    page = body_of(client_for(rep).get(f"/items/{first.pk}/"))
    assert '<dt class="col-sm-3">Status</dt><dd class="col-sm-9">In progress</dd>' in page


@pytest.mark.tc("TC-116")
def test_a_triager_and_an_admin_move_an_item_in_progress_to_ready_for_testing() -> None:
    rep = reporter()
    first, second = make_item(rep, status="In progress"), make_item(rep, status="In progress")
    assert move(client_for(triager()), first, "Ready for testing").status_code == 302
    assert move(client_for(make_admin()), second, "Ready for testing").status_code == 302
    assert stored(first).status == stored(second).status == "Ready for testing"


@pytest.mark.tc("TC-117")
def test_the_assignee_moves_in_progress_to_ready_for_testing_and_another_reporter_is_refused() -> (
    None
):
    rep, asg, other = reporter(), reporter("asg"), reporter("other")
    mine = make_item(rep, status="In progress", assignee=asg)
    not_mine = make_item(rep, status="In progress", assignee=asg)
    assert move(client_for(asg), mine, "Ready for testing").status_code == 302
    assert stored(mine).status == "Ready for testing"
    before = snapshot(not_mine)
    refused = move(client_for(other), not_mine, "Ready for testing")
    assert refused.status_code == 403
    assert snapshot(not_mine) == before
    assert len(audit_rows("access_denied")) == 1


@pytest.mark.tc("TC-118")
def test_a_triager_and_an_admin_move_ready_for_testing_to_completed() -> None:
    rep = reporter()
    first, second = (
        make_item(rep, status="Ready for testing"),
        make_item(rep, status="Ready for testing"),
    )
    assert move(client_for(triager()), first, "Completed").status_code == 302
    assert move(client_for(make_admin()), second, "Completed").status_code == 302
    assert stored(first).status == stored(second).status == "Completed"


@pytest.mark.tc("TC-119")
def test_a_triager_and_an_admin_send_ready_for_testing_back_to_in_progress() -> None:
    rep = reporter()
    first, second = (
        make_item(rep, status="Ready for testing"),
        make_item(rep, status="Ready for testing"),
    )
    assert move(client_for(triager()), first, "In progress").status_code == 302
    assert move(client_for(make_admin()), second, "In progress").status_code == 302
    assert stored(first).status == stored(second).status == "In progress"


@pytest.mark.tc("TC-120")
def test_reopening_a_completed_item_keeps_its_priority_and_rank() -> None:
    rep = reporter()
    make_item(rep, priority="High", title="first")
    make_item(rep, priority="High", title="second")
    done = make_item(rep, priority="High", status="Completed", title="third")
    assert (done.priority_id, done.level_rank) == (2, 3)
    assert move(client_for(triager()), done, "New").status_code == 302
    after = stored(done)
    assert (after.status, after.priority.name, after.level_rank) == ("New", "High", 3)
    assert level_ranks(2) == [("first", 1), ("second", 2), ("third", 3)]


# --- TC-121, TC-315, TC-262: a valid status that is not in the table is a 403 -------------------


@pytest.mark.tc("TC-121")
def test_requests_for_a_pair_outside_the_table_answer_403_with_the_message_and_change_nothing() -> (
    None
):
    item = make_item(reporter())
    client = client_for(triager())
    before = snapshot(item)
    for target in ("Completed", "Ready for testing"):
        response = move(client, item, target)
        assert response.status_code == 403
        assert TRANSITION_REFUSED in body_of(response)
    assert snapshot(item) == before and stored(item).status == "New"


@pytest.mark.tc("TC-315")
def test_every_valid_status_that_is_not_in_the_table_is_403_and_never_400() -> None:
    rep = reporter()
    new_item = make_item(rep)
    running = make_item(rep, status="In progress")
    finished = make_item(rep, status="Completed")
    client = client_for(triager())
    cases = [
        (new_item, "Completed"),
        (new_item, "Ready for testing"),
        (running, "Completed"),
        (finished, "In progress"),
    ]
    before = [snapshot(item) for item, _ in cases]
    for item, target in cases:
        response = move(client, item, target)
        assert response.status_code == 403, (item.status, target)
        assert TRANSITION_REFUSED in body_of(response)
    assert [snapshot(item) for item, _ in cases] == before


@pytest.mark.tc("TC-315")
def test_the_same_status_and_every_pair_outside_the_table_are_refused_for_every_role() -> None:
    rep, asg = reporter(), reporter("asg")
    allowed = {
        ("New", "In progress"),
        ("In progress", "Ready for testing"),
        ("Ready for testing", "Completed"),
        ("Ready for testing", "In progress"),
        ("Completed", "New"),
    }
    adm = make_admin()
    for start in STATUSES:
        for target in STATUSES:
            item = make_item(rep, status=start, assignee=asg)
            response = move(client_for(adm), item, target)
            expected = 302 if (start, target) in allowed else 403
            assert response.status_code == expected, (start, target)
            assert stored(item).status == (target if expected == 302 else start)


@pytest.mark.tc("TC-262")
def test_an_htmx_refusal_of_a_pair_is_a_fragment_with_the_message_for_the_notice_area() -> None:
    item = make_item(reporter())
    response = move(client_for(triager()), item, "Completed", **HX)
    body = body_of(response)
    assert response.status_code == 403 and response["X-Error-Fragment"] == "1"
    assert "<html" not in body and 'id="notice-area"' in body
    assert TRANSITION_REFUSED in body and ERROR_ID.search(body) is not None
    assert stored(item).status == "New"


# --- TC-310, TC-311: invalid values are 400 -----------------------------------------------------


@pytest.mark.tc("TC-310")
@pytest.mark.parametrize("bad", ["Done", "", "in progress", "Completed ", None])
def test_an_invalid_to_is_a_400_with_the_item_and_the_audit_log_unchanged(bad: str | None) -> None:
    item = make_item(reporter())
    client = client_for(triager())
    before, entries = snapshot(item), AuditLog.objects.count()
    response = move(client, item, bad)
    assert response.status_code == 400
    assert ERR_400 in body_of(response)
    assert snapshot(item) == before and AuditLog.objects.count() == entries


@pytest.mark.tc("TC-310")
def test_the_control_with_a_valid_to_is_302_and_the_item_shows_in_progress() -> None:
    item = make_item(reporter())
    client = client_for(triager())
    response = move(client, item, "In progress")
    assert response.status_code == 302
    assert "In progress" in body_of(client.get(f"/items/{item.pk}/"))


@pytest.mark.tc("TC-311")
@pytest.mark.parametrize("bad", ["Urgent", "", "high", None])
def test_an_invalid_priority_is_a_400_and_no_level_changes(bad: str | None) -> None:
    rep = reporter()
    make_item(rep, priority="High", title="h1")
    item = make_item(rep, priority="Low", title="low one")
    make_item(rep, priority="Low", title="low two")
    levels_before = {pk: level_ranks(pk) for pk in (1, 2, 3, 4)}
    before, entries = snapshot(item), AuditLog.objects.count()
    response = set_priority(client_for(triager()), item, bad)
    assert response.status_code == 400 and ERR_400 in body_of(response)
    assert snapshot(item) == before and AuditLog.objects.count() == entries
    assert {pk: level_ranks(pk) for pk in (1, 2, 3, 4)} == levels_before


@pytest.mark.tc("TC-311")
def test_the_control_with_a_valid_priority_is_302_and_the_item_shows_high() -> None:
    item = make_item(reporter(), priority="Low")
    client = client_for(triager())
    assert set_priority(client, item, "High").status_code == 302
    assert '<dd class="col-sm-9">High</dd>' in body_of(client.get(f"/items/{item.pk}/"))


@pytest.mark.parametrize(
    "version", [None, "", "abc", "-1", "1.5", " 1", "99999999999", "4294967296"]
)
def test_a_missing_or_malformed_version_is_a_400_on_all_three_actions(version: str | None) -> None:
    item = make_item(reporter())
    client = client_for(triager())
    before, entries = snapshot(item), AuditLog.objects.count()
    attempts = [
        client.post(
            f"/items/{item.pk}/status", _without_none({"to": "In progress", "version": version})
        ),
        client.post(
            f"/items/{item.pk}/priority", _without_none({"priority": "High", "version": version})
        ),
        client.post(
            f"/items/{item.pk}/assignee", _without_none({"assignee": "", "version": version})
        ),
    ]
    assert [r.status_code for r in attempts] == [400, 400, 400]
    assert snapshot(item) == before and AuditLog.objects.count() == entries


def _without_none(data: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if v is not None}


# --- TC-106, TC-107, TC-345: priority (API-014) -------------------------------------------------


@pytest.mark.tc("TC-106")
def test_a_triager_and_an_admin_set_the_priority_of_an_item_at_low_to_high() -> None:
    rep = reporter()
    first, second = make_item(rep, priority="Low"), make_item(rep, priority="Low")
    tri_client = client_for(triager())
    assert set_priority(tri_client, first, "High").status_code == 302
    assert set_priority(client_for(make_admin()), second, "High").status_code == 302
    assert stored(first).priority.name == stored(second).priority.name == "High"
    page = body_of(tri_client.get(f"/items/{first.pk}/"))
    assert '<dt class="col-sm-3">Priority</dt><dd class="col-sm-9">High</dd>' in page


@pytest.mark.tc("TC-107")
def test_a_moved_item_is_last_in_the_new_level_then_first_in_an_empty_one() -> None:
    rep = reporter()
    for n in (1, 2, 3):
        make_item(rep, priority="High", title=f"high {n}")
    moved = make_item(rep, priority="Low", title="L")
    client = client_for(triager())
    assert set_priority(client, moved, "High").status_code == 302
    assert level_ranks(2) == [("high 1", 1), ("high 2", 2), ("high 3", 3), ("L", 4)]
    assert level_ranks(4) == []
    assert set_priority(client, moved, "Critical").status_code == 302
    assert level_ranks(1) == [("L", 1)]
    assert level_ranks(2) == [("high 1", 1), ("high 2", 2), ("high 3", 3)]


@pytest.mark.tc("TC-345")
def test_an_htmx_request_with_an_unknown_level_is_a_400_fragment() -> None:
    item = make_item(reporter())
    before = snapshot(item)
    response = set_priority(client_for(triager()), item, "Urgent", **HX)
    body = body_of(response)
    assert response.status_code == 400 and response["X-Error-Fragment"] == "1"
    assert ERR_400 in body and ERROR_ID.search(body) is not None and "<html" not in body
    assert snapshot(item) == before


def test_a_priority_move_closes_the_gap_in_the_old_level_and_leaves_shifted_items_alone() -> None:
    rep = reporter()
    items = [make_item(rep, priority="Medium", title=f"m{n}") for n in (1, 2, 3, 4)]
    before = {item.pk: snapshot(item) for item in items}
    assert set_priority(client_for(triager()), items[1], "Low").status_code == 302
    assert level_ranks(3) == [("m1", 1), ("m3", 2), ("m4", 3)]
    assert level_ranks(4) == [("m2", 1)]
    for index in (0, 2, 3):  # a shifted item keeps its version and its updated date
        after = snapshot(items[index])
        assert after["version"] == before[items[index].pk]["version"] == 1
        assert after["updated_at"] == before[items[index].pk]["updated_at"]
    moved = stored(items[1])
    assert moved.version == 2 and moved.updated_at > items[1].updated_at


@pytest.mark.tc("TC-159")
def test_a_priority_move_writes_one_entry_naming_the_fields_and_the_same_level_writes_nothing() -> (
    None
):
    item = make_item(reporter(), priority="Low")
    client = client_for(triager())
    assert set_priority(client, item, "High").status_code == 302
    rows = audit_rows("priority_change")
    assert len(rows) == 1 and rows[0].detail == "priority,rank"
    assert (rows[0].target_type, rows[0].target_id) == ("item", item.pk)
    before = snapshot(item)
    again = set_priority(client, item, "High")  # already High: nothing to save
    assert again.status_code == 302
    assert snapshot(item) == before and len(audit_rows("priority_change")) == 1


def test_the_htmx_priority_answer_is_the_whole_action_area_with_the_new_version_and_position() -> (
    None
):
    rep = reporter()
    make_item(rep, priority="High", title="first high")
    item = make_item(rep, priority="Low")
    response = set_priority(client_for(triager()), item, "High", **HX)
    body = body_of(response)
    assert response.status_code == 200 and "<html" not in body
    assert 'id="action-area"' in body and 'name="priority"' in body and 'name="assignee"' in body
    assert hidden_versions(body) == {"2"}
    assert fill("msg.rank_moved", n=2, m=2, priority="High") in body
    assert 'id="item-facts"' in body and 'hx-swap-oob="true"' in body  # the facts follow
    assert '<dd class="col-sm-9">High</dd>' in body


def test_crossing_priority_changes_do_not_deadlock_and_keep_both_levels_one_to_n() -> None:
    rep = reporter()
    ups = [make_item(rep, priority="Low", title=f"up {n}") for n in range(3)]
    downs = [make_item(rep, priority="High", title=f"down {n}") for n in range(3)]

    def job(item: Item, level: str) -> int:
        return int(set_priority(client_for(triager()), item, level).status_code)

    jobs = [lambda i=i: job(i, "High") for i in ups] + [lambda i=i: job(i, "Low") for i in downs]
    results = run_in_parallel(jobs)
    assert results == [302] * 6
    for level in (2, 4):
        ranks = sorted(Item.objects.filter(priority_id=level).values_list("level_rank", flat=True))
        assert ranks == [1, 2, 3]


# --- TC-053, TC-054, TC-052, TC-261: assignee (API-015) -----------------------------------------


@pytest.mark.tc("TC-054")
def test_a_triager_sets_and_clears_the_assignee() -> None:
    rep = reporter()
    item = make_item(rep)
    client = client_for(triager())
    assert set_assignee(client, item, rep.pk).status_code == 302
    assert rep.display_name in body_of(client.get(f"/items/{item.pk}/"))
    assert stored(item).assignee_id == rep.pk
    assert set_assignee(client, item, "").status_code == 302
    assert text("msg.no_assignee") in body_of(client.get(f"/items/{item.pk}/"))
    assert stored(item).assignee_id is None


@pytest.mark.tc("TC-053")
def test_a_disabled_or_unknown_assignee_is_a_400_and_an_enabled_one_is_set() -> None:
    rep = reporter()
    disabled = make_user("Reporter", prefix="dis", is_enabled=False)
    item = make_item(rep)
    client = client_for(triager())
    before, entries = snapshot(item), AuditLog.objects.count()
    for value in (disabled.pk, 99_999_999):
        response = set_assignee(client, item, value)
        assert response.status_code == 400
        assert ASSIGNEE_INVALID in body_of(response)
        assert snapshot(item) == before and AuditLog.objects.count() == entries
    assert set_assignee(client, item, rep.pk).status_code == 302
    assert stored(item).assignee_id == rep.pk


@pytest.mark.parametrize("value", ["abc", "1.5", "-3", " 4", "0x10", "1" * 11, None])
def test_an_assignee_that_is_not_a_user_id_is_a_400_with_the_message(value: str | None) -> None:
    item = make_item(reporter())
    before = snapshot(item)
    response = set_assignee(client_for(triager()), item, value)
    assert response.status_code == 400 and ASSIGNEE_INVALID in body_of(response)
    assert snapshot(item) == before


@pytest.mark.tc("TC-261")
def test_an_htmx_request_with_a_disabled_user_is_a_400_fragment_with_the_message() -> None:
    disabled = make_user("Reporter", prefix="dis", is_enabled=False)
    item = make_item(reporter())
    before = snapshot(item)
    response = set_assignee(client_for(triager()), item, disabled.pk, **HX)
    body = body_of(response)
    assert response.status_code == 400 and response["X-Error-Fragment"] == "1"
    assert ASSIGNEE_INVALID in body and 'id="notice-area"' in body and "<html" not in body
    assert snapshot(item) == before


@pytest.mark.tc("TC-052")
def test_a_disabled_and_an_anonymised_assignee_show_disabled_and_a_reassignment_shows_the_new_one(
    settings: Any, tmp_path: Any
) -> None:
    settings.TRACKER_LEDGER_PATH = str(tmp_path / "anonymisations.jsonl")
    rep = make_user("Reporter", prefix="rep")
    other = make_user("Reporter", prefix="gone")
    first = make_item(rep, assignee=rep)
    second = make_item(rep, assignee=other)
    rep.is_enabled = False
    rep.save(update_fields=["is_enabled"])
    other.is_enabled = False
    other.save(update_fields=["is_enabled"])
    anonymise(other, "operator")
    other.refresh_from_db()
    tri = triager()
    new_assignee = reporter("new")
    client = client_for(tri)
    page_one = body_of(client.get(f"/items/{first.pk}/"))
    assert f"{rep.display_name} (disabled)" in page_one
    page_two = body_of(client.get(f"/items/{second.pk}/"))
    assert f"Anonymised user {other.pk} (disabled)" in page_two
    # neither disabled account is offered by the picker
    assert f'<option value="{rep.pk}"' not in page_one
    assert f'<option value="{other.pk}"' not in page_one
    assert f'<option value="{new_assignee.pk}"' in page_one
    assert set_assignee(client, first, new_assignee.pk).status_code == 302
    assert new_assignee.display_name in body_of(client.get(f"/items/{first.pk}/"))


@pytest.mark.tc("TC-159")
def test_an_assignee_change_writes_one_entry_with_the_field_name_only() -> None:
    rep = reporter()
    item = make_item(rep)
    client = client_for(triager())
    assert set_assignee(client, item, rep.pk).status_code == 302
    rows = audit_rows("assignee_change")
    assert len(rows) == 1 and rows[0].detail == "assignee"
    assert (rows[0].target_type, rows[0].target_id) == ("item", item.pk)
    before = snapshot(item)
    assert set_assignee(client, item, rep.pk).status_code == 302  # already set: nothing written
    assert snapshot(item) == before and len(audit_rows("assignee_change")) == 1


def test_the_picker_lists_enabled_users_only_and_only_for_triager_and_admin() -> None:
    rep = reporter()
    gone = make_user("Reporter", prefix="gone", is_enabled=False)
    item = make_item(rep)
    staff = body_of(client_for(triager()).get(f"/items/{item.pk}/"))
    assert f'<option value="{rep.pk}"' in staff and f'<option value="{gone.pk}"' not in staff
    assert f'<option value="">{text("msg.no_assignee")}</option>' in staff
    own = body_of(client_for(rep).get(f"/items/{item.pk}/"))
    assert 'name="assignee"' not in own and 'name="priority"' not in own


def test_the_htmx_assignee_answer_is_the_whole_action_area_with_the_new_version() -> None:
    rep = reporter()
    item = make_item(rep)
    response = set_assignee(client_for(triager()), item, rep.pk, **HX)
    body = body_of(response)
    assert response.status_code == 200 and "<html" not in body
    assert 'id="action-area"' in body and hidden_versions(body) == {"2"}
    assert f'<option value="{rep.pk}" selected>' in body
    assert f'<dd class="col-sm-9">{rep.display_name}</dd>' in body  # the facts follow


# --- the action area of the item page -----------------------------------------------------------


def test_the_buttons_are_exactly_the_moves_the_viewing_user_may_make() -> None:
    rep, asg = reporter(), reporter("asg")
    cases = [
        ("New", ["In progress"]),
        ("In progress", ["Ready for testing"]),
        ("Ready for testing", ["In progress", "Completed"]),
        ("Completed", ["New"]),
    ]
    tri = client_for(triager())
    for status, offered in cases:
        item = make_item(rep, status=status, assignee=asg)
        page = body_of(tri.get(f"/items/{item.pk}/"))
        assert re.findall(r'name="to" value="([^"]+)"', page) == offered
    running = make_item(rep, status="In progress", assignee=asg)
    assert re.findall(
        r'name="to" value="([^"]+)"', body_of(client_for(asg).get(f"/items/{running.pk}/"))
    ) == ["Ready for testing"]
    other_page = body_of(client_for(reporter("other")).get(f"/items/{running.pk}/"))
    assert 'name="to"' not in other_page and text("msg.read_only") in other_page


def test_a_second_action_in_a_row_with_the_version_of_the_fragment_succeeds() -> None:
    item = make_item(reporter())
    client = client_for(triager())
    first = body_of(move(client, item, "In progress", **HX))
    (version,) = hidden_versions(first)
    assert version == "2"
    second = move(client, item, "Ready for testing", version=version, **HX)
    assert second.status_code == 200 and hidden_versions(body_of(second)) == {"3"}
    assert stored(item).status == "Ready for testing"


@pytest.mark.tc("TC-278")
def test_the_status_redirect_carries_the_notice_that_shows_once() -> None:
    item = make_item(reporter())
    client = client_for(triager())
    response = move(client, item, "In progress")
    assert response.status_code == 302
    assert response["Location"] == f"/items/{item.pk}/?notice=status_changed"
    page = body_of(client.get(response["Location"]))
    assert page.count(text("msg.status_changed")) == 1
    assert text("msg.status_changed") in notice_area(page)


def test_the_htmx_status_answer_names_the_saved_status_and_has_no_redirect() -> None:
    item = make_item(reporter())
    response = move(client_for(triager()), item, "In progress", **HX)
    body = body_of(response)
    assert response.status_code == 200
    assert fill("msg.status_changed_to", status="In progress") in body
    assert 'id="action-area"' in body and 'name="to" value="Ready for testing"' in body


# --- the order of the checks, versions and rights -----------------------------------------------


def test_a_reporter_is_refused_all_three_actions_and_each_refusal_is_audited() -> None:
    rep = reporter()
    item = make_item(rep)
    client = client_for(rep)
    before = snapshot(item)
    assert move(client, item, "In progress").status_code == 403
    assert set_priority(client, item, "High").status_code == 403
    assert set_assignee(client, item, rep.pk).status_code == 403
    assert snapshot(item) == before
    assert len(audit_rows("access_denied")) == 3


def test_a_policy_refusal_wins_over_an_invalid_value_and_an_unknown_item_over_both() -> None:
    rep = reporter()
    item = make_item(rep)
    client = client_for(rep)
    assert move(client, item, "Done").status_code == 403
    assert set_priority(client, item, "Urgent").status_code == 403
    assert set_assignee(client, item, "abc").status_code == 403
    assert move(client, item, "In progress", version="abc").status_code == 403
    tri = client_for(triager())
    assert tri.post("/items/999999/status", {"to": "Done"}).status_code == 404
    assert tri.post("/items/999999/priority", {"priority": "Urgent"}).status_code == 404
    assert tri.post("/items/999999/assignee", {"assignee": "abc"}).status_code == 404
    anonymous = signed_in_client(rep, key="not-a-session")
    assert anonymous.post(f"/items/{item.pk}/status", {"to": "In progress"}).status_code == 302


def test_a_bad_value_or_version_is_a_400_before_a_stale_version_is_a_409() -> None:
    item = make_item(reporter())
    client = client_for(triager())
    assert move(client, item, "Completed", version="abc").status_code == 400  # CD-07
    assert move(client, item, "Completed", version="9").status_code == 409  # stale before the table
    assert move(client, item, "Done", version="1").status_code == 400
    assert move(client, item, "In progress", version="abc").status_code == 400
    assert set_priority(client, item, "Urgent", version="7").status_code == 400  # not 409
    assert set_assignee(client, item, "abc", version="7").status_code == 400


def test_a_forbidden_pair_with_the_current_version_is_403_with_the_message_and_an_audit_entry() -> (
    None
):
    item = make_item(reporter())
    response = move(client_for(triager()), item, "Completed", version=1)
    assert response.status_code == 403 and TRANSITION_REFUSED in body_of(response)
    assert len(audit_rows("access_denied")) == 1 and not audit_rows("status_change")
    assert stored(item).status == "New" and stored(item).version == 1


@pytest.mark.tc("TC-267")
def test_a_stale_htmx_priority_request_is_a_409_fragment_with_the_stale_text() -> None:
    item = make_item(reporter(), priority="Low")
    tri, adm = client_for(triager()), client_for(make_admin())
    assert (
        adm.post(f"/items/{item.pk}/status", {"to": "In progress", "version": 1}).status_code == 302
    )
    before = snapshot(item)
    response = set_priority(tri, item, "High", version=1, **HX)
    body = body_of(response)
    assert response.status_code == 409 and response["X-Error-Fragment"] == "1"
    assert conflict_messages["stale"] in body and 'id="notice-area"' in body
    assert snapshot(item) == before


@pytest.mark.parametrize("action", ["status", "priority", "assignee"])
def test_a_stale_version_is_409_and_nothing_is_written_on_each_action(action: str) -> None:
    rep = reporter()
    item = make_item(rep)
    tri = client_for(triager())
    assert move(tri, item, "In progress").status_code == 302  # version is now 2
    before, entries = snapshot(item), AuditLog.objects.count()
    if action == "status":
        response = move(tri, item, "Ready for testing", version=1)
    elif action == "priority":
        response = set_priority(tri, item, "High", version=1)
    else:
        response = set_assignee(tri, item, rep.pk, version=1)
    assert response.status_code == 409
    assert conflict_messages["stale"] in body_of(response)
    assert snapshot(item) == before and AuditLog.objects.count() == entries
    forged = move(tri, item, "Ready for testing", version=9)  # a higher version is stale too
    assert forged.status_code == 409


def test_the_second_of_two_identical_moves_is_a_409_not_a_403() -> None:
    item = make_item(reporter())
    first, second = client_for(triager()), client_for(make_admin())
    assert move(first, item, "In progress", version=1).status_code == 302
    response = move(second, item, "In progress", version=1)
    assert response.status_code == 409
    assert len(audit_rows("status_change")) == 1 and not audit_rows("access_denied")


def test_two_simultaneous_moves_with_one_version_let_exactly_one_win() -> None:
    item = make_item(reporter())
    clients = [client_for(triager()) for _ in range(2)]
    results = run_in_parallel(
        [lambda c=c: move(c, item, "In progress", version=1).status_code for c in clients]
    )
    assert sorted(results) == [302, 409]
    assert stored(item).version == 2 and len(audit_rows("status_change")) == 1


def test_rights_are_checked_again_on_the_locked_row(monkeypatch: pytest.MonkeyPatch) -> None:
    """The decorator reads the item unlocked; a right that is gone on the locked row is refused."""
    rep, asg = reporter(), reporter("asg")
    item = make_item(rep, status="In progress", assignee=asg)
    client = client_for(asg)
    before, entries = snapshot(item), AuditLog.objects.count()
    real = service.Item.objects.select_for_update

    def reassigned_after_the_first_read() -> Any:
        Item.objects.filter(pk=item.pk).update(assignee_id=None)
        return real()

    monkeypatch.setattr(service.Item.objects, "select_for_update", reassigned_after_the_first_read)
    response = move(client, item, "Ready for testing", version=1)
    monkeypatch.undo()
    assert response.status_code == 403 and TRANSITION_REFUSED in body_of(response)
    after = snapshot(item)
    assert after["status"] == before["status"] and after["version"] == before["version"]
    assert AuditLog.objects.filter(action="status_change").count() == 0
    assert AuditLog.objects.count() == entries + 1  # the access_denied entry only


@pytest.mark.tc("TC-159")
def test_a_status_change_writes_one_entry_with_the_field_name_and_no_value() -> None:
    item = make_item(reporter())
    assert move(client_for(triager()), item, "In progress").status_code == 302
    rows = audit_rows("status_change")
    assert len(rows) == 1 and rows[0].detail == "status"
    assert (rows[0].target_type, rows[0].target_id, rows[0].outcome) == ("item", item.pk, "success")
    after = stored(item)
    assert after.version == 2 and after.updated_at > item.updated_at


def test_a_refused_move_writes_access_denied_and_no_status_change() -> None:
    item = make_item(reporter())
    assert move(client_for(triager()), item, "Completed").status_code == 403
    assert len(audit_rows("access_denied")) == 1 and not audit_rows("status_change")


def test_wrong_methods_are_405_on_the_three_actions() -> None:
    item = make_item(reporter())
    client = client_for(triager())
    for action in ("status", "priority", "assignee"):
        assert client.get(f"/items/{item.pk}/{action}").status_code == 405


def test_a_priority_move_fails_closed_when_a_level_row_is_missing() -> None:
    item = make_item(reporter(), priority="Low")
    PriorityLevel.objects.filter(pk=2).delete()
    before = snapshot(item)
    response = set_priority(client_for(triager()), item, "High")
    assert response.status_code == 500 and snapshot(item) == before


def test_a_priority_move_retries_once_after_a_deadlock(monkeypatch: pytest.MonkeyPatch) -> None:
    item = make_item(reporter(), priority="Low")
    real = rank.lock_levels
    calls: list[int] = []

    def deadlock_once(*ids: int) -> None:
        calls.append(1)
        if len(calls) == 1:
            raise rank.OperationalError(rank.DEADLOCK, "Deadlock found")
        real(*ids)

    monkeypatch.setattr(rank, "lock_levels", deadlock_once)
    response = set_priority(client_for(triager()), item, "High")
    assert response.status_code == 302 and len(calls) == 2
    assert stored(item).priority.name == "High" and len(audit_rows("priority_change")) == 1


# --- TC-044: a role change takes effect at the next request -------------------------------------


@pytest.mark.tc("TC-044")
def test_a_reporter_made_triager_can_change_the_priority_at_the_next_request() -> None:
    adm = make_admin()
    rep = reporter()
    item = make_item(rep, priority="Low")
    rep_client = client_for(rep)
    refused = set_priority(rep_client, item, "High")
    assert refused.status_code == 403
    assert stored(item).priority.name == "Low"
    changed = client_for(adm).post(f"/manage/users/{rep.pk}/role", {"role": "Triager"})
    assert changed.status_code == 302
    accepted = set_priority(rep_client, item, "High")
    assert accepted.status_code == 302
    assert "High" in body_of(rep_client.get(f"/items/{item.pk}/"))
    assert stored(item).priority.name == "High"


# --- TC-347, TC-348: HTMX refusals --------------------------------------------------------------


@pytest.mark.tc("TC-347")
def test_an_unknown_item_is_a_404_fragment_for_htmx_and_stores_nothing() -> None:
    adm = make_admin()
    entries = AuditLog.objects.count()
    response = client_for(adm).post(
        "/items/999999/status", {"to": "In progress", "version": 1}, **HX
    )
    body = body_of(response)
    assert response.status_code == 404 and response["X-Error-Fragment"] == "1"
    assert MESSAGES["msg.err_404"] in body and ERROR_ID.search(body) is not None
    assert Item.objects.count() == 0 and AuditLog.objects.count() == entries


@pytest.mark.tc("TC-348")
def test_a_forced_exception_in_the_status_service_is_a_500_fragment_and_the_status_stays(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    item = make_item(reporter())
    client = client_for(triager())
    before = snapshot(item)

    def forced(*args: Any, **kwargs: Any) -> None:
        raise DatabaseError("forced failure inside the status service")

    monkeypatch.setattr(audit, "record", forced)  # after the update: the savepoint rolls it back
    response = move(client, item, "In progress", **HX)
    monkeypatch.undo()
    body = body_of(response)
    assert response.status_code == 500 and response["X-Error-Fragment"] == "1"
    assert MESSAGES["msg.err_500"] in body and ERROR_ID.search(body) is not None
    assert "Traceback" not in body and "forced failure" not in body
    assert snapshot(item) == before and stored(item).status == "New"


# --- CSRF (the control the {% csrf_token %} markers of the action forms stand for) --------------


def test_action_posts_without_a_csrf_token_are_refused_and_change_nothing() -> None:
    rep = reporter()
    item = make_item(rep, priority="Low")
    client = client_for(triager(), enforce_csrf_checks=True)
    before = snapshot(item)
    refused = [
        client.post(f"/items/{item.pk}/status", {"to": "In progress", "version": 1}),
        client.post(f"/items/{item.pk}/priority", {"priority": "High", "version": 1}),
        client.post(f"/items/{item.pk}/assignee", {"assignee": rep.pk, "version": 1}),
    ]
    assert [r.status_code for r in refused] == [403, 403, 403]
    assert snapshot(item) == before
    token = csrf_token_of(body_of(client.get(f"/items/{item.pk}/")))
    for path, data in (
        ("status", {"to": "In progress", "version": "1"}),
        ("priority", {"priority": "High", "version": "2"}),
        ("assignee", {"assignee": str(rep.pk), "version": "3"}),
    ):
        assert post_with_csrf(client, f"/items/{item.pk}/{path}", token, data).status_code == 302
    after = stored(item)
    assert (after.status, after.priority.name, after.assignee_id, after.version) == (
        "In progress",
        "High",
        rep.pk,
        4,
    )


def test_an_expired_session_on_an_action_post_redirects_to_the_login() -> None:
    item = make_item(reporter())
    client = signed_in_client(triager(), key="expired-key", enforce_csrf_checks=True)
    response = client.post(f"/items/{item.pk}/status", {"to": "In progress", "version": 1})
    assert response.status_code == 302 and response["Location"].startswith("/login?")
    assert stored(item).status == "New"
