"""INC-09 tests: item ranking (API-016, API-017; MOD-006, DAT-003, DAT-004).

TC-108, TC-110, TC-112 to TC-114, TC-126, TC-211, TC-264 to TC-266, TC-312 to TC-314 and TC-339
are the planned cases; the other tests have no TC and check what INC-09 builds around them (the
audit entries, the two-step renumber, compaction, the version rules, the answers, CSRF). They need
MariaDB, so they run in CI (CD-01) and are deselected locally with ``-m "not db"``. TC-211 also has
a database-free twin in ``test_items_rank_units.py``. Every value is generated. ``urls_accounts``
is the real URL configuration plus one test route.
"""

from __future__ import annotations

import random
import re
from typing import Any

import pytest
from django.db import connection, transaction
from django.db.models import F

from accounts.models import User
from accounts_support import csrf_token_of, make_user, post_with_csrf, signed_in_client
from admin_support import make_admin, run_in_parallel
from audit.models import AuditLog
from items import rank, service
from items.models import Item, PriorityLevel
from items_support import capture, ensure_levels, make_item, snapshot, titles_in_order
from tracker.errors import MESSAGES, conflict_messages
from tracker.messages import TEXT, fill

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
    pytest.mark.urls("urls_accounts"),
]

HX = {"HTTP_HX_REQUEST": "true"}
ERR_400 = MESSAGES["msg.err_400"]
RANK_FAILED = TEXT["msg.rank_failed"]
ERROR_ID = re.compile(r"Error ID: [0-9a-f]{12}")
LEVEL_IDS = (1, 2, 3, 4)
LEVEL_NAMES = {1: "Critical", 2: "High", 3: "Medium", 4: "Low"}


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


def stored(item: Item) -> Item:
    return Item.objects.select_related("priority").get(pk=item.pk)


def level_titles(priority_id: int) -> list[str]:
    rows = Item.objects.filter(priority_id=priority_id).order_by("level_rank")
    return [row.title for row in rows]


def level_ranks(priority_id: int) -> list[int]:
    rows = Item.objects.filter(priority_id=priority_id).order_by("level_rank")
    return [row.level_rank for row in rows]


def assert_every_level_is_one_to_n() -> None:
    for priority_id in LEVEL_IDS:
        size = Item.objects.filter(priority_id=priority_id).count()
        assert level_ranks(priority_id) == list(range(1, size + 1)), priority_id


def snap_all(items: list[Item]) -> dict[int, dict[str, Any]]:
    return {item.pk: snapshot(item) for item in items}


def make_level(owner: User, priority: str, count: int) -> list[Item]:
    return [
        make_item(owner, priority=priority, title=f"{priority} {n}") for n in range(1, count + 1)
    ]


def rank_post(client: Any, item: Item, position: Any, version: Any = None, **extra: Any) -> Any:
    """POST API-016 with the stored version unless one is given; None leaves a key out."""
    current = Item.objects.get(pk=item.pk).version if version is None else version
    data = {"position": position, "version": current}
    return client.post(
        f"/items/{item.pk}/rank", {k: v for k, v in data.items() if v is not None}, **extra
    )


def step_post(client: Any, item: Item, direction: Any, version: Any = None, **extra: Any) -> Any:
    """POST API-017 with the stored version unless one is given; None leaves a key out."""
    current = Item.objects.get(pk=item.pk).version if version is None else version
    data = {"direction": direction, "version": current}
    return client.post(
        f"/items/{item.pk}/move", {k: v for k, v in data.items() if v is not None}, **extra
    )


def set_priority(client: Any, item: Item, priority: str, **extra: Any) -> Any:
    version = Item.objects.get(pk=item.pk).version
    return client.post(
        f"/items/{item.pk}/priority", {"priority": priority, "version": version}, **extra
    )


# --- TC-108, TC-110: drag and the buttons (API-016, API-017) ------


@pytest.mark.tc("TC-108")
def test_a_drag_to_position_one_persists_and_the_move_column_is_hidden_under_a_filter() -> None:
    rep = reporter()
    a, b = make_level(rep, "High", 2)
    tri = client_for(triager())
    assert (a.level_rank, b.level_rank) == (1, 2)
    response = rank_post(tri, b, 1)
    assert response.status_code == 302
    assert level_ranks(2) == [1, 2] and level_titles(2) == [b.title, a.title]
    page = body_of(tri.get("/items/"))  # the reload
    assert titles_in_order(page, [a.title, b.title]) == [b.title, a.title]
    assert '<th scope="col">Move</th>' in page
    for query in ({"status": "New"}, {"type": "requirement"}, {"status": "New", "type": "bug"}):
        filtered = body_of(tri.get("/items/", query))
        assert '<th scope="col">Move</th>' not in filtered, query
        assert "/move" not in filtered and "data-drag-handle" not in filtered, query


@pytest.mark.tc("TC-110")
def test_up_and_down_move_one_place_and_the_edges_change_nothing_and_say_so() -> None:
    rep = reporter()
    a, b, c = make_level(rep, "Medium", 3)
    tri = client_for(triager())

    up = step_post(tri, b, "up", **HX)  # rank 2 up
    assert up.status_code == 200
    assert fill("msg.rank_moved", n=1, m=3, priority="Medium") in body_of(up)
    assert level_titles(3) == [b.title, a.title, c.title]

    down = step_post(tri, a, "down", **HX)  # a is now on rank 2: down
    assert down.status_code == 200
    assert fill("msg.rank_moved", n=3, m=3, priority="Medium") in body_of(down)
    assert level_titles(3) == [b.title, c.title, a.title]

    before = {item.pk: snapshot(item) for item in (a, b, c)}
    entries = AuditLog.objects.count()
    top = step_post(tri, b, "up", **HX)  # the top item up
    bottom = step_post(tri, a, "down", **HX)  # the bottom item down
    assert top.status_code == bottom.status_code == 200
    assert fill("msg.rank_edge", edge="top", priority="Medium") in body_of(top)
    assert fill("msg.rank_edge", edge="bottom", priority="Medium") in body_of(bottom)
    assert {item.pk: snapshot(item) for item in (a, b, c)} == before
    assert AuditLog.objects.count() == entries

    page = body_of(tri.get("/items/"))  # reload: the moves persisted
    assert titles_in_order(page, [a.title, b.title, c.title]) == [b.title, c.title, a.title]
    assert level_ranks(3) == [1, 2, 3]


def test_a_move_without_htmx_is_a_302_to_the_list_and_the_edge_is_a_302_too() -> None:
    a, b = make_level(reporter(), "Low", 2)
    tri = client_for(triager())
    response = step_post(tri, b, "up")
    assert response.status_code == 302 and response["Location"] == "/items/"
    assert level_titles(4) == [b.title, a.title]
    edge = step_post(tri, b, "up")
    assert edge.status_code == 302 and level_titles(4) == [b.title, a.title]


# --- TC-112, TC-114: ranks stay exactly 1 to n ------


@pytest.mark.tc("TC-112")
def test_after_every_action_the_ranks_of_every_affected_level_are_exactly_one_to_n() -> None:
    rep = reporter()
    items = make_level(rep, "High", 5)
    tri = client_for(triager())
    assert_every_level_is_one_to_n()

    assert rank_post(tri, items[4], 1).status_code == 302  # drag the last to the top
    assert_every_level_is_one_to_n()
    assert rank_post(tri, items[0], 5).status_code == 302  # drag one to the bottom
    assert_every_level_is_one_to_n()
    assert step_post(tri, items[2], "down").status_code == 302
    assert_every_level_is_one_to_n()
    assert step_post(tri, items[3], "up").status_code == 302
    assert_every_level_is_one_to_n()

    assert capture(tri, priority="High", title="captured into High").status_code == 302
    assert_every_level_is_one_to_n()
    assert Item.objects.filter(priority_id=2).count() == 6

    into = make_item(rep, priority="Low", title="Low into High")
    assert set_priority(tri, into, "High").status_code == 302  # into the level
    assert_every_level_is_one_to_n()
    assert Item.objects.filter(priority_id=2).count() == 7 and level_ranks(4) == []

    assert set_priority(tri, items[1], "Critical").status_code == 302  # out of the level
    assert_every_level_is_one_to_n()
    assert set_priority(tri, items[0], "Low").status_code == 302  # out of the level, from the top
    assert_every_level_is_one_to_n()
    assert [Item.objects.filter(priority_id=p).count() for p in LEVEL_IDS] == [1, 5, 0, 1]


@pytest.mark.tc("TC-114")
def test_a_capture_takes_the_next_rank_of_a_filled_level_and_rank_one_of_an_empty_one() -> None:
    rep = reporter()
    make_level(rep, "High", 3)
    client = client_for(rep)
    assert capture(client, title="new high", priority="High").status_code == 302
    assert capture(client, title="new low", priority="Low").status_code == 302
    high, low = Item.objects.get(title="new high"), Item.objects.get(title="new low")
    assert (high.priority_id, high.level_rank) == (2, 4)
    assert (low.priority_id, low.level_rank) == (4, 1)
    page = body_of(client.get(f"/items/{high.pk}/"))
    assert '<dt class="col-sm-3">Rank position</dt><dd class="col-sm-9">4</dd>' in page
    page = body_of(client.get(f"/items/{low.pk}/"))
    assert '<dt class="col-sm-3">Rank position</dt><dd class="col-sm-9">1</dd>' in page
    assert_every_level_is_one_to_n()


# --- TC-113, TC-339: concurrency ------


@pytest.mark.tc("TC-113")
def test_two_captures_into_an_empty_level_and_two_moves_at_once_keep_the_ranks_exact() -> None:
    rep = reporter()
    assert Item.objects.filter(priority_id=1).count() == 0
    clients = [client_for(rep) for _ in range(2)]
    statuses = run_in_parallel(
        [lambda c=c: int(capture(c, priority="Critical").status_code) for c in clients]
    )
    assert statuses == [302, 302]
    assert level_ranks(1) == [1, 2]

    # two items of one level are moved at the same moment (each with its own version)
    first, second, third = make_level(rep, "Medium", 3)
    tri_clients = [client_for(triager()) for _ in range(2)]
    results = run_in_parallel(
        [
            lambda: int(rank_post(tri_clients[0], third, 1).status_code),
            lambda: int(step_post(tri_clients[1], second, "up").status_code),
        ]
    )
    assert results == [302, 302]  # no duplicate key error reaches either user
    assert level_ranks(3) == [1, 2, 3]
    assert sorted(level_titles(3)) == sorted([first.title, second.title, third.title])
    assert_every_level_is_one_to_n()


@pytest.mark.tc("TC-339")
def test_eight_simultaneous_captures_into_a_level_of_three_give_the_ranks_one_to_eleven() -> None:
    rep = reporter()
    make_level(rep, "High", 3)
    with connection.cursor() as cursor:
        cursor.execute("SELECT @@transaction_isolation")
        assert str(cursor.fetchone()[0]).upper().replace("-", " ") == "READ COMMITTED"
    clients = [client_for(make_user("Reporter", prefix=f"cap{n}")) for n in range(8)]
    statuses = run_in_parallel(
        [lambda c=c: int(capture(c, priority="High").status_code) for c in clients]
    )
    assert statuses == [302] * 8
    assert Item.objects.filter(priority_id=2).count() == 11
    assert level_ranks(2) == list(range(1, 12))
    assert len(audit_rows("item_create")) == 8


def test_two_moves_of_one_item_with_one_version_let_exactly_one_win() -> None:
    items = make_level(reporter(), "Medium", 3)
    clients = [client_for(triager()) for _ in range(2)]
    results = run_in_parallel(
        [lambda c=c: int(step_post(c, items[1], "up", version=1).status_code) for c in clients]
    )
    assert sorted(results) == [302, 409]
    assert stored(items[1]).version == 2 and len(audit_rows("rank_change")) == 1
    assert level_ranks(3) == [1, 2, 3]


def test_a_move_and_a_priority_change_at_the_same_time_keep_both_levels_one_to_n() -> None:
    rep = reporter()
    medium = make_level(rep, "Medium", 4)
    high = make_level(rep, "High", 3)
    tri = [client_for(triager()) for _ in range(3)]
    results = run_in_parallel(
        [
            lambda: int(rank_post(tri[0], medium[3], 1).status_code),
            lambda: int(set_priority(tri[1], medium[0], "High").status_code),
            lambda: int(step_post(tri[2], high[2], "up").status_code),
        ]
    )
    assert sorted(results) == [302, 302, 302]
    assert_every_level_is_one_to_n()


# --- TC-126: a stale version is a 409 on all five actions ------


@pytest.mark.tc("TC-126")
@pytest.mark.parametrize("htmx", [False, True])
def test_every_action_with_an_old_version_is_a_409_and_changes_and_audits_nothing(
    htmx: bool,
) -> None:
    rep = reporter()
    others = make_level(rep, "Medium", 2)
    item = others[1]
    assert (
        client_for(make_admin())
        .post(f"/items/{item.pk}/status", {"to": "In progress", "version": 1})
        .status_code
        == 302
    )  # a later change by another user: the stored version is 2
    assert stored(item).version == 2
    extra = HX if htmx else {}
    tri = client_for(triager())
    requests = {
        "status": lambda: tri.post(
            f"/items/{item.pk}/status", {"to": "Ready for testing", "version": 1}, **extra
        ),
        "priority": lambda: tri.post(
            f"/items/{item.pk}/priority", {"priority": "High", "version": 1}, **extra
        ),
        "assignee": lambda: tri.post(
            f"/items/{item.pk}/assignee", {"assignee": str(rep.pk), "version": 1}, **extra
        ),
        "rank": lambda: rank_post(tri, item, 1, version=1, **extra),
        "move": lambda: step_post(tri, item, "up", version=1, **extra),
    }
    for name, send in requests.items():
        before = snap_all(others)
        entries = AuditLog.objects.count()
        response = send()
        body = body_of(response)
        assert response.status_code == 409, name
        assert conflict_messages["stale"] in body, name
        assert "Content-Security-Policy" in response, name
        assert (response.get("X-Error-Fragment") == "1") is htmx, name
        assert ("<html" in body) is not htmx, name  # SCR-016 page, or the notice fragment
        assert snap_all(others) == before, name
        assert AuditLog.objects.count() == entries, name


# --- TC-211: random sequences keep every level exactly 1 to n ------


@pytest.mark.tc("TC-211")
def test_a_thousand_random_sequences_of_capture_move_and_priority_change_keep_ranks_one_to_n() -> (
    None
):
    """The real rank service on four levels (database); the pure planning has a local twin."""
    generator = random.Random(211)  # noqa: S311 - a fixed test seed, so a failure can be repeated
    user = triager()
    ids = {1: "Critical", 2: "High", 3: "Medium", 4: "Low"}
    for counter in range(1, 1001):
        total = Item.objects.count()
        kind = generator.choice(("capture", "rank", "step", "priority"))
        if total < 3:
            kind = "capture"
        elif kind == "capture" and total >= 30:  # keep the levels small: moves write whole levels
            kind = "rank"
        if kind == "capture":
            service.capture(
                user,
                {
                    "type": "requirement",
                    "title": f"t{counter}",
                    "description": "d",
                    "priority": ids[generator.choice(LEVEL_IDS)],
                },
            )
        else:
            item = Item.objects.order_by("id")[generator.randrange(total)]
            if kind == "rank":
                size = Item.objects.filter(priority_id=item.priority_id).count()
                service.change_rank(user, item.pk, item.version, generator.randint(1, size))
            elif kind == "step":
                service.step_rank(user, item.pk, item.version, generator.choice((-1, 1)))
            else:
                service.change_priority(
                    user, item.pk, item.version, ids[generator.choice(LEVEL_IDS)]
                )
        assert_every_level_is_one_to_n()


# --- TC-264 to TC-266: HTMX refusals show msg.rank_failed ------


@pytest.mark.tc("TC-264")
def test_an_htmx_position_beyond_the_level_is_a_400_fragment_with_the_rank_failed_text() -> None:
    items = make_level(reporter(), "High", 4)
    before = level_titles(2)
    response = rank_post(client_for(triager()), items[0], 5, **HX)  # n plus 1
    body = body_of(response)
    assert response.status_code == 400 and response["X-Error-Fragment"] == "1"
    assert 'id="notice-area"' in body and RANK_FAILED in body and "<html" not in body
    assert ERROR_ID.search(body) is not None
    assert level_titles(2) == before and level_ranks(2) == [1, 2, 3, 4]
    assert not audit_rows("rank_change")


@pytest.mark.tc("TC-265")
def test_an_htmx_move_by_a_reporter_is_a_403_fragment_with_the_rank_failed_text() -> None:
    rep = reporter()
    items = make_level(rep, "Medium", 3)
    response = step_post(client_for(rep), items[1], "up", **HX)
    body = body_of(response)
    assert response.status_code == 403 and response["X-Error-Fragment"] == "1"
    assert RANK_FAILED in body and "<html" not in body and ERROR_ID.search(body) is not None
    assert level_titles(3) == [item.title for item in items] and level_ranks(3) == [1, 2, 3]
    assert not audit_rows("rank_change") and len(audit_rows("access_denied")) == 1


@pytest.mark.tc("TC-266")
def test_a_forced_exception_in_the_rank_service_is_a_500_fragment_and_the_ranks_stay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    items = make_level(reporter(), "Medium", 3)
    client = client_for(triager())
    before = [snapshot(item) for item in items]

    def fails_between_the_two_steps(rows: list[tuple[int, int]], order: Any) -> None:
        Item.objects.filter(pk__in=[pk for pk, _ in rows]).update(
            level_rank=F("level_rank") + rank.SHIFT
        )  # step one of the renumber is written ...
        raise RuntimeError("forced failure inside the rank service")  # ... and then it fails

    monkeypatch.setattr(rank, "_write_order", fails_between_the_two_steps)
    response = step_post(client, items[1], "up", **HX)
    monkeypatch.undo()
    body = body_of(response)
    assert response.status_code == 500 and response["X-Error-Fragment"] == "1"
    assert RANK_FAILED in body and ERROR_ID.search(body) is not None
    assert "Traceback" not in body and "forced failure" not in body and "<html" not in body
    assert [snapshot(item) for item in items] == before
    assert level_ranks(3) == [1, 2, 3] and not audit_rows("rank_change")


# --- TC-312 to TC-314: invalid input is a 400 ------


@pytest.mark.tc("TC-312")
def test_every_invalid_position_is_a_400_and_the_limits_are_accepted() -> None:
    items = make_level(reporter(), "Medium", 3)
    item = items[1]
    client = client_for(triager())
    before, entries = level_titles(3), AuditLog.objects.count()
    for position in ("0", "4", "-1", "abc", "1.5", "", None):
        response = rank_post(client, item, position)
        assert response.status_code == 400, position
        assert ERR_400 in body_of(response), position
        assert level_titles(3) == before and level_ranks(3) == [1, 2, 3], position
        assert AuditLog.objects.count() == entries, position
    assert rank_post(client, item, "1").status_code == 302
    assert level_ranks(3) == [1, 2, 3] and level_titles(3)[0] == item.title
    assert rank_post(client, item, "3").status_code == 302
    assert level_ranks(3) == [1, 2, 3] and level_titles(3)[2] == item.title


@pytest.mark.tc("TC-313")
def test_every_invalid_direction_is_a_400_and_up_and_down_move_one_place() -> None:
    items = make_level(reporter(), "Medium", 3)
    item = items[1]
    client = client_for(triager())
    before, entries = level_titles(3), AuditLog.objects.count()
    for direction in ("sideways", "", "UP", "up ", None):
        response = step_post(client, item, direction)
        assert response.status_code == 400, direction
        assert ERR_400 in body_of(response), direction
        assert level_titles(3) == before and level_ranks(3) == [1, 2, 3], direction
        assert AuditLog.objects.count() == entries, direction
    assert step_post(client, item, "up").status_code == 302
    assert level_titles(3).index(item.title) == 0
    assert step_post(client, item, "down").status_code == 302
    assert level_titles(3).index(item.title) == 1


@pytest.mark.tc("TC-314")
def test_a_missing_or_malformed_version_is_a_400_on_the_four_actions_and_never_a_409() -> None:
    rep = reporter()
    make_level(rep, "High", 2)
    others = make_level(rep, "Medium", 3)
    item = others[1]
    client = client_for(triager())
    bad_versions = (None, "", "abc", "1.5", "1e2", "0x1")
    posts = {
        "status": ("/status", {"to": "In progress"}),
        "priority": ("/priority", {"priority": "High"}),
        "rank": ("/rank", {"position": "1"}),
        "move": ("/move", {"direction": "up"}),
    }
    before = {
        pk: snapshot(Item.objects.get(pk=pk)) for pk in Item.objects.values_list("pk", flat=True)
    }
    entries = AuditLog.objects.count()
    sent = 0
    for htmx in (False, True):
        extra = HX if htmx else {}
        for name, (path, fields) in posts.items():
            for version in bad_versions:
                data = dict(fields)
                if version is not None:
                    data["version"] = version
                response = client.post(f"/items/{item.pk}{path}", data, **extra)
                sent += 1
                assert response.status_code == 400, (name, version, htmx)
                if htmx:
                    assert response["X-Error-Fragment"] == "1", (name, version)
                else:
                    assert ERR_400 in body_of(response), (name, version)
    assert sent == 48
    after = {
        pk: snapshot(Item.objects.get(pk=pk)) for pk in Item.objects.values_list("pk", flat=True)
    }
    assert after == before and AuditLog.objects.count() == entries

    for name in ("status", "priority", "rank", "move"):  # the controls with the current version
        path, fields = posts[name]
        version = Item.objects.get(pk=item.pk).version
        response = client.post(f"/items/{item.pk}{path}", {**fields, "version": version})
        assert response.status_code == 302, name
    assert_every_level_is_one_to_n()


# --- what INC-09 builds around the planned cases ------


@pytest.mark.tc("TC-159", "TC-161")
def test_a_move_writes_one_entry_naming_the_field_and_only_the_moved_item_changes() -> None:
    items = make_level(reporter(), "Medium", 4)
    before = {item.pk: snapshot(item) for item in items}
    tri = triager()
    assert rank_post(client_for(tri), items[3], 1).status_code == 302
    rows = audit_rows("rank_change")
    assert len(rows) == 1 and rows[0].detail == "rank"
    assert (rows[0].target_type, rows[0].target_id, rows[0].actor_user_id) == (
        "item",
        items[3].pk,
        tri.pk,
    )
    moved = stored(items[3])
    assert moved.version == 2 and moved.updated_at > items[3].updated_at
    for item in items[:3]:  # shifted items keep their version and date, and have no entry
        after = snapshot(item)
        assert after["version"] == before[item.pk]["version"] == 1
        assert after["updated_at"] == before[item.pk]["updated_at"]
        assert after["level_rank"] == before[item.pk]["level_rank"] + 1


def test_a_drag_to_the_place_the_item_already_has_writes_nothing() -> None:
    items = make_level(reporter(), "Medium", 3)
    before, entries = snapshot(items[1]), AuditLog.objects.count()
    response = rank_post(client_for(triager()), items[1], 2, **HX)
    assert response.status_code == 200
    assert fill("msg.rank_moved", n=2, m=3, priority="Medium") in body_of(response)
    assert snapshot(items[1]) == before and AuditLog.objects.count() == entries


def test_the_other_levels_are_not_touched_by_a_move() -> None:
    rep = reporter()
    medium = make_level(rep, "Medium", 3)
    low = make_level(rep, "Low", 3)
    before = [snapshot(item) for item in low]
    assert rank_post(client_for(triager()), medium[2], 1).status_code == 302
    assert [snapshot(item) for item in low] == before


def test_an_admin_may_rank_too() -> None:
    items = make_level(reporter(), "Medium", 2)
    assert step_post(client_for(make_admin()), items[1], "up").status_code == 302
    assert level_titles(3) == [items[1].title, items[0].title]


def test_the_htmx_answer_is_the_levels_table_body_with_the_new_versions_and_the_text() -> None:
    items = make_level(reporter(), "Medium", 3)
    make_level(reporter(), "High", 1)
    response = step_post(client_for(triager()), items[2], "up", **HX)
    body = body_of(response)
    assert response.status_code == 200 and "<html" not in body and "<table" not in body
    assert body.lstrip().startswith("<tbody>") and body.count("<tbody>") == 1
    assert 'role="status"' in body and fill("msg.rank_moved", n=2, m=3, priority="Medium") in body
    assert titles_in_order(body, [item.title for item in items]) == [
        items[0].title,
        items[2].title,
        items[1].title,
    ]
    assert "High 1" not in body  # the level only
    versions = re.findall(r'<tr data-item-id="(\d+)" data-version="(\d+)"', body)
    assert dict(versions) == {
        str(items[0].pk): "1",
        str(items[1].pk): "1",
        str(items[2].pk): "2",
    }
    assert f'hx-post="/items/{items[0].pk}/move"' in body
    assert "no-store" in response["Cache-Control"]


def test_a_second_move_with_the_version_of_the_answer_succeeds() -> None:
    items = make_level(reporter(), "Medium", 3)
    client = client_for(triager())
    body = body_of(step_post(client, items[2], "up", **HX))
    version = dict(re.findall(r'<tr data-item-id="(\d+)" data-version="(\d+)"', body))[
        str(items[2].pk)
    ]
    again = step_post(client, items[2], "up", version=version, **HX)
    assert again.status_code == 200 and level_titles(3)[0] == items[2].title


def test_the_list_shows_the_rank_controls_to_triager_and_admin_only() -> None:
    rep = reporter()
    item = make_item(rep)
    marker = f'action="/items/{item.pk}/move"'
    staff = body_of(client_for(triager()).get("/items/"))
    assert staff.count(marker) == 2 and f'id="move-up-{item.pk}"' in staff
    assert f'id="move-down-{item.pk}"' in staff and "Drag to reorder: " in staff
    assert f'name="version" value="{item.version}"' in staff
    assert marker not in body_of(client_for(make_admin()).get("/items/", {"status": "New"}))
    assert marker in body_of(client_for(make_admin()).get("/items/"))
    reporter_page = body_of(client_for(rep).get("/items/"))
    assert marker not in reporter_page and "data-drag-handle" not in reporter_page


def test_a_stale_move_is_a_409_before_the_right_is_looked_at() -> None:
    """CD-07 by analogy: the version of the locked row first, so an old request is stale."""
    items = make_level(reporter(), "Medium", 2)
    tri = client_for(triager())
    assert step_post(tri, items[1], "up").status_code == 302  # version is now 2
    entries = AuditLog.objects.count()
    response = step_post(tri, items[1], "down", version=1)
    assert response.status_code == 409 and conflict_messages["stale"] in body_of(response)
    assert AuditLog.objects.count() == entries and not audit_rows("access_denied")


def test_a_move_of_an_item_that_left_its_level_meanwhile_is_stale(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The level comes from an unlocked read; a concurrent priority change that wins makes the
    request stale (a move of the item in the level it is in now would be a different request)."""
    items = make_level(reporter(), "Medium", 2)
    real = rank.lock_levels

    def concurrent_change() -> None:
        Item.objects.filter(pk=items[1].pk).update(priority_id=4, level_rank=1)

    def moved_away_first(*ids: int) -> None:
        run_in_parallel([concurrent_change])  # its own connection: committed before the lock
        real(*ids)

    monkeypatch.setattr(rank, "lock_levels", moved_away_first)
    response = step_post(client_for(triager()), items[1], "up", version=1)
    monkeypatch.undo()
    assert response.status_code == 409 and conflict_messages["stale"] in body_of(response)
    assert (stored(items[1]).priority_id, stored(items[1]).level_rank) == (4, 1)
    assert level_ranks(3) == [1] and not audit_rows("rank_change")


def test_the_right_is_checked_again_on_the_locked_row(monkeypatch: pytest.MonkeyPatch) -> None:
    items = make_level(reporter(), "Medium", 2)
    before = [snapshot(item) for item in items]
    monkeypatch.setattr(service, "can", lambda *args, **kwargs: False)
    response = step_post(client_for(triager()), items[1], "up", version=1)
    monkeypatch.undo()
    assert response.status_code == 403
    assert [snapshot(item) for item in items] == before and not audit_rows("rank_change")
    assert len(audit_rows("access_denied")) == 1


def test_a_reporter_is_refused_with_the_generic_page_and_an_audit_entry() -> None:
    rep = reporter()
    items = make_level(rep, "Medium", 2)
    client = client_for(rep)
    for response in (rank_post(client, items[1], 1), step_post(client, items[1], "up")):
        assert response.status_code == 403 and MESSAGES["msg.err_403"] in body_of(response)
    assert level_titles(3) == [item.title for item in items]
    assert len(audit_rows("access_denied")) == 2 and not audit_rows("rank_change")


def test_a_policy_refusal_wins_over_a_bad_value_and_an_unknown_item_over_both() -> None:
    rep = reporter()
    item = make_item(rep)
    assert rank_post(client_for(rep), item, "abc", version="x").status_code == 403
    assert step_post(client_for(rep), item, "sideways", version="x").status_code == 403
    tri = client_for(triager())
    assert rank_post(tri, Item(pk=999999), "abc", version="x").status_code == 404
    assert step_post(tri, Item(pk=999999), "up", version=1, **HX).status_code == 404


def test_a_bad_value_is_a_400_before_a_stale_version_is_a_409() -> None:
    items = make_level(reporter(), "Medium", 3)
    tri = client_for(triager())
    assert step_post(tri, items[0], "down").status_code == 302  # the stored version is now 2
    assert rank_post(tri, items[0], "9", version=1).status_code == 400
    assert step_post(tri, items[0], "sideways", version=1).status_code == 400
    assert rank_post(tri, items[0], "1", version=1).status_code == 409


def test_wrong_methods_are_405_on_both_endpoints() -> None:
    item = make_item(reporter())
    client = client_for(triager())
    for path in ("rank", "move"):
        assert client.get(f"/items/{item.pk}/{path}").status_code == 405
        assert client.put(f"/items/{item.pk}/{path}").status_code == 405


def test_rank_posts_without_a_csrf_token_are_refused_and_change_nothing() -> None:
    items = make_level(reporter(), "Medium", 3)
    client = client_for(triager(), enforce_csrf_checks=True)
    before = [snapshot(item) for item in items]
    refused = [
        client.post(f"/items/{items[2].pk}/rank", {"position": "1", "version": "1"}),
        client.post(f"/items/{items[2].pk}/move", {"direction": "up", "version": "1"}),
    ]
    assert [r.status_code for r in refused] == [403, 403]
    assert [snapshot(item) for item in items] == before
    token = csrf_token_of(body_of(client.get("/items/")))
    path = f"/items/{items[2].pk}"
    assert (
        post_with_csrf(
            client, f"{path}/move", token, {"direction": "up", "version": "1"}
        ).status_code
        == 302
    )
    assert (
        post_with_csrf(client, f"{path}/rank", token, {"position": "1", "version": "2"}).status_code
        == 302
    )
    assert level_titles(3)[0] == items[2].title


def test_a_deadlock_in_a_move_is_retried_once(monkeypatch: pytest.MonkeyPatch) -> None:
    items = make_level(reporter(), "Medium", 3)
    real = rank.lock_levels
    calls: list[int] = []

    def deadlock_once(*ids: int) -> None:
        calls.append(1)
        if len(calls) == 1:
            raise rank.OperationalError(rank.DEADLOCK, "Deadlock found")
        real(*ids)

    monkeypatch.setattr(rank, "lock_levels", deadlock_once)
    response = step_post(client_for(triager()), items[2], "up")
    assert response.status_code == 302 and len(calls) == 2
    assert level_titles(3)[1] == items[2].title and len(audit_rows("rank_change")) == 1
    assert_every_level_is_one_to_n()


def test_a_lock_on_a_level_row_that_does_not_exist_fails_closed() -> None:
    with pytest.raises(PriorityLevel.DoesNotExist), transaction.atomic():
        rank.lock_levels(3, 9)


def test_the_renumber_repairs_a_gap_and_writes_only_the_ranks() -> None:
    items = make_level(reporter(), "Medium", 4)
    Item.objects.filter(pk=items[0].pk).update(level_rank=5)
    Item.objects.filter(pk=items[1].pk).update(level_rank=9)
    Item.objects.filter(pk=items[2].pk).update(level_rank=20)
    Item.objects.filter(pk=items[3].pk).update(level_rank=21)
    before = [snapshot(item) for item in items]
    with transaction.atomic():
        rank.lock_levels(3)
        rank.renumber(3)
    assert level_ranks(3) == [1, 2, 3, 4] and level_titles(3) == [i.title for i in items]
    for item, old in zip(items, before, strict=True):
        after = snapshot(item)
        assert after["version"] == old["version"] and after["updated_at"] == old["updated_at"]


def test_the_two_step_renumber_never_shows_a_duplicate_to_the_unique_index() -> None:
    items = make_level(reporter(), "Medium", 6)
    with transaction.atomic():
        rank.lock_levels(3)
        result = rank.move_to(items[5], 1)  # every rank in the level changes
    assert (result.position, result.size, result.changed) == (1, 6, True)
    assert level_ranks(3) == [1, 2, 3, 4, 5, 6] and level_titles(3)[0] == items[5].title
    assert max(Item.objects.values_list("level_rank", flat=True)) == 6  # the shift is undone


def test_the_service_refuses_a_position_outside_the_level_under_the_lock() -> None:
    items = make_level(reporter(), "Medium", 3)
    user = triager()
    for position in (0, 4):
        with pytest.raises(rank.PositionOutOfRange):
            service.change_rank(user, items[0].pk, 1, position)
    assert level_ranks(3) == [1, 2, 3] and not audit_rows("rank_change")
    with pytest.raises(rank.PositionOutOfRange):
        rank.reorder([1, 2, 3], 2, 4)
    with pytest.raises(RuntimeError):  # an order that is not the set of rows fails closed
        rank._write_order([(1, 1), (2, 2)], [1, 3])
