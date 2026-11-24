"""INC-09 tests that need no database: the pure planning of the rank service, the level table body
and the error texts of the rank routes rendered from plain contexts. They run locally with
``pytest -m "not db"``.

TC-211 is tagged here too: the rank service plans every order with the pure ``reorder`` and
``ranks_of`` (no ORM), so 1,000 random sequences of capture, move and priority change can run
without MariaDB. ``test_items_rank.py`` runs the same kind of sequence through the real service.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from django.template.loader import render_to_string
from django.test import RequestFactory

from items import rank
from items.forms import MoveForm, RankForm
from tracker.errors import MESSAGES, handler403, handler500
from tracker.messages import TEXT, fill

TEMPLATES = Path(__file__).resolve().parent.parent / "src" / "items" / "templates" / "items"


# --- the pure planning ------


@pytest.mark.tc("TC-211")
def test_a_thousand_random_sequences_keep_every_planned_level_exactly_one_to_n() -> None:
    generator = random.Random(211)  # noqa: S311 - a fixed test seed, not a secret
    levels: dict[int, list[int]] = {1: [], 2: [], 3: [], 4: []}
    next_id = 0
    for _ in range(1000):
        kind = generator.choice(("capture", "move", "step", "priority"))
        every = [pk for order in levels.values() for pk in order]
        if not every:
            kind = "capture"
        if kind == "capture":
            next_id += 1
            levels[generator.choice(list(levels))].append(next_id)  # last in the level
        else:
            pk = generator.choice(every)
            level = next(number for number, order in levels.items() if pk in order)
            order = levels[level]
            if kind == "move":
                position = generator.randint(1, len(order))
                levels[level] = rank.reorder(order, pk, position)
                assert levels[level].index(pk) == position - 1
                assert [o for o in levels[level] if o != pk] == [o for o in order if o != pk]
            elif kind == "step":
                target = order.index(pk) + 1 + generator.choice((-1, 1))
                if 1 <= target <= len(order):
                    levels[level] = rank.reorder(order, pk, target)
            else:
                new_level = generator.choice(list(levels))
                if new_level != level:
                    order.remove(pk)  # the gap closes: the ranks below move up
                    levels[new_level].append(pk)
        assert sorted(pk for order in levels.values() for pk in order) == sorted(
            {pk for order in levels.values() for pk in order}
        )  # no item twice, none lost
        for order in levels.values():
            assert list(rank.ranks_of(order).values()) == list(range(1, len(order) + 1))


def test_reorder_moves_one_item_and_keeps_the_others_in_their_order() -> None:
    assert rank.reorder([1, 2, 3, 4], 4, 1) == [4, 1, 2, 3]
    assert rank.reorder([1, 2, 3, 4], 1, 4) == [2, 3, 4, 1]
    assert rank.reorder([1, 2, 3, 4], 2, 3) == [1, 3, 2, 4]
    assert rank.reorder([1, 2, 3, 4], 3, 3) == [1, 2, 3, 4]
    assert rank.reorder([7], 7, 1) == [7]


@pytest.mark.parametrize("position", [0, 5, -1, 100])
def test_reorder_refuses_a_position_outside_the_level(position: int) -> None:
    with pytest.raises(rank.PositionOutOfRange):
        rank.reorder([1, 2, 3, 4], 2, position)


def test_reorder_refuses_an_item_that_is_not_in_the_level() -> None:
    with pytest.raises(LookupError):
        rank.reorder([1, 2, 3], 9, 1)


def test_ranks_of_gives_exactly_one_to_n() -> None:
    assert rank.ranks_of([]) == {}
    assert rank.ranks_of([30, 10, 20]) == {30: 1, 10: 2, 20: 3}


def test_the_renumber_shift_leaves_room_below_the_database_check() -> None:
    assert rank.SHIFT == 100_000 and rank.SHIFT + 1000 <= 1_000_000  # ck_item_rank (DAT-004)


def test_a_step_is_one_place() -> None:
    item = SimpleNamespace(pk=1, priority_id=1)
    with pytest.raises(ValueError, match="one place"):
        rank.move_step(item, 2)  # type: ignore[arg-type]


# --- the forms ------


@pytest.mark.parametrize("position", ["0", "1", "3", "1000", "0000000007"])
def test_the_rank_form_reads_digits_only(position: str) -> None:
    form = RankForm({"position": position, "version": "1"})
    assert form.is_valid() and form.cleaned_data["position"] == int(position)


@pytest.mark.parametrize("position", ["-1", "abc", "1.5", "", " 2", "2 ", "1e2", "0x1", "1" * 11])
def test_the_rank_form_refuses_anything_that_is_not_digits(position: str) -> None:
    assert not RankForm({"position": position, "version": "1"}).is_valid()
    assert not RankForm({"version": "1"}).is_valid()


@pytest.mark.parametrize("direction", ["up", "down"])
def test_the_move_form_accepts_exactly_up_and_down(direction: str) -> None:
    assert MoveForm({"direction": direction, "version": "2"}).is_valid()


@pytest.mark.parametrize("direction", ["sideways", "", "UP", "up ", " down", "Down", "left"])
def test_the_move_form_refuses_everything_else_without_stripping_or_folding_case(
    direction: str,
) -> None:
    assert not MoveForm({"direction": direction, "version": "2"}).is_valid()
    assert not MoveForm({"version": "2"}).is_valid()


def test_the_rank_forms_refuse_a_bad_version() -> None:
    for version in ("", "abc", "1.5", "1e2", "0x1", "-1"):
        assert not RankForm({"position": "1", "version": version}).is_valid()
        assert not MoveForm({"direction": "up", "version": version}).is_valid()
    assert not RankForm({"position": "1"}).is_valid()


# --- the level table body ------


def _row(pk: int, title: str, rank_: int, version: int = 1) -> SimpleNamespace:
    return SimpleNamespace(
        pk=pk,
        title=title,
        type="bug",
        status="New",
        level_rank=rank_,
        version=version,
        assignee=None,
        updated_at=datetime(2025, 1, 2, 3, 4, 5, tzinfo=UTC),
    )


def _level(**extra: Any) -> dict[str, Any]:
    context: dict[str, Any] = {
        "level": {
            "name": "High",
            "priority_id": 2,
            "items": [_row(5, "First <b>item</b>", 1, 3), _row(6, "Second", 2)],
        },
        "show_move": True,
    }
    context.update(extra)
    return context


def test_the_level_body_has_a_row_with_the_version_and_the_controls_for_each_item() -> None:
    body = render_to_string("items/_level.html", _level())
    assert body.startswith("<tbody>") and body.count("<tr data-item-id=") == 2
    assert '<tr data-item-id="5" data-version="3">' in body
    for pk, version in ((5, 3), (6, 1)):
        assert f'action="/items/{pk}/move"' in body and f'hx-post="/items/{pk}/move"' in body
        assert body.count(f'name="version" value="{version}"') >= 2
        assert f'id="move-up-{pk}"' in body and f'id="move-down-{pk}"' in body
    assert 'name="direction" value="up"' in body and 'name="direction" value="down"' in body
    assert 'hx-target="closest tbody"' in body and 'hx-swap="outerHTML"' in body
    assert "data-drag-handle" in body


def test_the_controls_name_the_item_and_the_title_is_escaped() -> None:
    body = render_to_string("items/_level.html", _level())
    assert 'aria-label="Drag to reorder: First &lt;b&gt;item&lt;/b&gt;"' in body
    assert '<span class="visually-hidden"> First &lt;b&gt;item&lt;/b&gt;</span>' in body
    assert "<b>item</b>" not in body


def test_the_level_body_has_no_controls_when_the_move_column_is_off() -> None:
    body = render_to_string("items/_level.html", _level(show_move=False))
    assert "/move" not in body and "data-drag-handle" not in body and "<form" not in body


def test_the_status_text_is_the_first_row_and_a_live_region() -> None:
    text = fill("msg.rank_moved", n=2, m=2, priority="High")
    body = render_to_string("items/_level.html", _level(move_text=text))
    assert body.index(text) < body.index("<tr data-item-id=")
    assert 'role="status" aria-live="polite"' in body
    assert 'role="status"' not in render_to_string("items/_level.html", _level())


def test_the_edge_text_names_the_edge_and_the_level() -> None:
    assert fill("msg.rank_edge", edge="top", priority="High") == "Already at the top of High."
    assert fill("msg.rank_edge", edge="bottom", priority="Low") == "Already at the bottom of Low."


def test_every_rank_form_line_keeps_the_csrf_token_and_posts_to_the_move_endpoint() -> None:
    source = (TEMPLATES / "_level.html").read_text(encoding="utf-8")
    lines = [line for line in source.splitlines() if "<form" in line]
    assert len(lines) == 2
    for line in lines:
        assert "{% csrf_token %}" in line and "/items/{{ item.pk }}/move" in line
        assert 'method="post"' in line and "hx-post=" in line


def test_the_list_includes_one_level_body_per_level_and_stays_free_of_inline_script() -> None:
    levels = [
        {"name": "High", "priority_id": 2, "items": [_row(1, "A", 1)]},
        {"name": "Low", "priority_id": 4, "items": [_row(2, "B", 1)]},
    ]
    page = render_to_string(
        "items/_list.html",
        {"has_items": True, "levels": levels, "empty_text": "", "show_move": True},
    )
    assert page.count("<tbody>") == 2 and page.count("data-drag-handle") == 2
    source = (TEMPLATES / "_level.html").read_text(encoding="utf-8")
    assert "style=" not in source and "<script" not in source and " onclick=" not in source
    assert "|safe" not in source and "mark_safe" not in source


# --- the error texts of the two rank routes ------


def _request(url_name: str, *, htmx: bool) -> Any:
    request = RequestFactory().post(
        "/items/1/move", **({"HTTP_HX_REQUEST": "true"} if htmx else {})
    )
    request.resolver_match = SimpleNamespace(url_name=url_name)  # type: ignore[assignment]
    return request


@pytest.mark.parametrize("url_name", ["item_rank", "item_move"])
@pytest.mark.parametrize("handler", [handler403, handler500])
def test_an_htmx_403_or_500_on_a_rank_route_shows_the_rank_failed_text(
    url_name: str, handler: Any
) -> None:
    response = handler(_request(url_name, htmx=True))
    body = response.content.decode()
    assert response["X-Error-Fragment"] == "1" and TEXT["msg.rank_failed"] in body
    assert MESSAGES["msg.err_403"] not in body and MESSAGES["msg.err_500"] not in body


@pytest.mark.parametrize("handler, key", [(handler403, "msg.err_403"), (handler500, "msg.err_500")])
def test_other_routes_and_normal_requests_keep_the_generic_texts(handler: Any, key: str) -> None:
    other = handler(_request("item_priority", htmx=True)).content.decode()
    assert MESSAGES[key] in other and TEXT["msg.rank_failed"] not in other
    normal = handler(_request("item_move", htmx=False)).content.decode()
    assert MESSAGES[key] in normal and TEXT["msg.rank_failed"] not in normal
