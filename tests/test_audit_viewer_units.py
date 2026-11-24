"""INC-12 unit tests of the audit viewer rules (API-031, MOD-009): no database, run locally.

The planned cases that need MariaDB (TC-057, TC-058, TC-326) are in ``test_audit_viewer.py``; these
tests check the pure rules they rely on: the date range, the allowlisted action, the page bound,
the page links and the actor and target text. They map to no TC. Every value is generated.
"""

from __future__ import annotations

import ipaddress
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from audit import viewer
from audit.codes import ACTION_CODES


def parse(**query: str | list[str]) -> viewer.Filters:
    return viewer.parse_filters({k: ([v] if isinstance(v, str) else v) for k, v in query.items()})


def test_no_filter_means_page_one_of_everything() -> None:
    assert parse() == viewer.Filters(start=None, end=None, action=None, page=1)


def test_empty_values_mean_not_set() -> None:
    assert parse(**{"from": "", "to": "", "action": "", "page": ""}) == parse()


def test_a_date_range_is_read_as_utc_calendar_days_and_to_includes_its_whole_day() -> None:
    filters = parse(**{"from": "2026-03-11", "to": "2026-03-10"})
    assert filters.lower_bound() == datetime(2026, 3, 11, 0, 0, 0, tzinfo=UTC)
    # the first instant NOT listed is midnight of the day after `to`
    assert filters.upper_bound() == datetime(2026, 3, 11, 0, 0, 0, tzinfo=UTC)
    assert filters.start == date(2026, 3, 11) and filters.end == date(2026, 3, 10)


@pytest.mark.parametrize(
    "value",
    [
        "2026-13-01",  # no such month
        "2026-02-30",  # no such day
        "11/03/2026",
        "20260311",  # fromisoformat would accept this; the allowed form is YYYY-MM-DD
        "2026-W10-3",
        "2026-3-11",
        "2026-03-11 ",
        "2026-03-11\n",
        " 2026-03-11",
        "2026-03-11T00:00:00",
        "1999-12-31",  # before the first year the viewer accepts
        "9999-12-31",
        "０２６-03-11",  # non-ASCII digits
        "x" * 400,
    ],
)
def test_a_date_that_is_not_yyyy_mm_dd_is_refused(value: str) -> None:
    with pytest.raises(viewer.BadQuery):
        parse(**{"from": value})
    with pytest.raises(viewer.BadQuery):
        parse(to=value)


def test_the_action_must_be_one_of_the_fixed_codes() -> None:
    for code in ACTION_CODES:
        assert parse(action=code).action == code
    for bad in (
        "no_such_action",
        "LOGIN_SUCCESS",
        "login_success ",
        "login_success\n",
        "%",
        "' OR 1=1",
    ):
        with pytest.raises(viewer.BadQuery):
            parse(action=bad)


@pytest.mark.parametrize("page", ["0", "-1", "abc", "1.5", " 1", "1 ", "1234567", "٣", "+2"])
def test_a_page_must_be_a_positive_integer_of_at_most_six_digits(page: str) -> None:
    with pytest.raises(viewer.BadQuery):
        parse(page=page)


def test_a_repeated_parameter_is_refused() -> None:
    for name in ("from", "to", "action", "page"):
        with pytest.raises(viewer.BadQuery):
            viewer.parse_filters({name: ["1", "2"]})


def test_page_count_is_at_least_one_and_rounds_up() -> None:
    size = viewer.PAGE_SIZE
    assert [viewer.page_count(n) for n in (0, 1, size, size + 1, 2 * size, 2 * size + 1)] == [
        1,
        1,
        1,
        2,
        2,
        3,
    ]


def test_page_links_carry_only_validated_values() -> None:
    filters = parse(**{"from": "2026-03-11", "to": "2026-03-12", "action": "login_success"})
    assert viewer.query_for(filters, 1) == "from=2026-03-11&to=2026-03-12&action=login_success"
    assert viewer.query_for(filters, 3).endswith("&page=3")
    assert viewer.query_for(parse(), 1) == ""


def test_the_actor_and_target_text_use_ids_and_fixed_words_only() -> None:
    assert viewer.actor_text("user", 12, None) == "User 12"
    assert viewer.actor_text("operator", None, None) == "Operator"
    assert viewer.actor_text("system", None, None) == "System"
    packed = ipaddress.ip_address("203.0.113.9").packed
    assert viewer.actor_text("address", None, packed) == "Address 203.0.113.9"
    assert viewer.actor_text("address", None, memoryview(packed)) == "Address 203.0.113.9"
    assert viewer.actor_text("address", None, b"\x01") == "Address (unreadable)"
    assert viewer.target_text("item", 5) == "item 5"
    assert viewer.target_text(None, None) == "-"


def test_the_audit_template_marks_nothing_safe_and_has_no_inline_style() -> None:
    source = (
        Path(viewer.__file__)
        .parent.joinpath("templates", "audit", "list.html")
        .read_text(encoding="utf-8")
    )
    assert "|safe" not in source and "mark_safe" not in source and "autoescape off" not in source
    assert "style=" not in source and "<style" not in source and "<script" not in source
