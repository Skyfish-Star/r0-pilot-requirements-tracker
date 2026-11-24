"""INC-12 tests: the Admin audit viewer (API-031; MOD-009, DAT-007, UC-027, SCR-014).

TC-057, TC-058 and TC-326 are the planned cases; the other tests have no TC and check what the
viewer builds around them (the policy, the allowlisted filter, the page bound, what is shown and
what is not). They need MariaDB, so they run in CI (CD-01) and are deselected locally with
``-m "not db"``. The rules without a database are in ``test_audit_viewer_units.py``. Every value
is generated.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from accounts_support import make_user, new_client, signed_in_client
from admin_support import admin_client, make_admin
from audit.models import AuditLog
from tracker.errors import MESSAGES
from tracker.messages import TEXT

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
    pytest.mark.urls("urls_accounts"),
]

PATH = "/manage/audit"
ERR_400 = MESSAGES["msg.err_400"]
EMPTY = TEXT["msg.audit_empty"]
ROW = re.compile(r"<tr>\s*(<td>.*?)</tr>", re.S)
CELL = re.compile(r"<td>(.*?)</td>", re.S)
TIME = re.compile(r'<time datetime="([^"]+)">([^<]*)</time>')
TAGS = re.compile(r"<[^>]+>")


def entry(
    when: datetime, action: str = "login_success", actor: int | None = 7, **extra: Any
) -> AuditLog:
    """One audit row at ``when`` (UTC) with a user actor unless ``extra`` says otherwise."""
    fields: dict[str, Any] = {
        "occurred_at": when,
        "actor_type": "user",
        "actor_user_id": actor,
        "action": action,
        "outcome": "success",
    }
    fields.update(extra)
    return AuditLog.objects.create(**fields)


def at(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)  # noqa: DTZ007


def rows_of(body: str) -> list[list[str]]:
    """The table rows as lists of cell text (markup removed), in page order."""
    table = body.split("<tbody>", 1)[1] if "<tbody>" in body else ""
    return [
        [TAGS.sub("", cell).strip() for cell in CELL.findall(row)] for row in ROW.findall(table)
    ]


def times_of(body: str) -> list[str]:
    """The ``datetime`` attribute of every ``<time>`` element of the table, in page order."""
    table = body.split("<tbody>", 1)[1] if "<tbody>" in body else ""
    return [match.group(1) for match in TIME.finditer(table)]


def get(client: Any, query: str = "", **extra: Any) -> Any:
    return client.get(f"{PATH}?{query}" if query else PATH, **extra)


@pytest.mark.tc("TC-057")
def test_an_empty_audit_log_shows_the_message_and_no_error() -> None:
    assert AuditLog.objects.count() == 0
    response = get(admin_client(make_admin()))
    body = response.content.decode()
    assert response.status_code == 200
    assert EMPTY == "No audit entries." and EMPTY in body
    assert "<tbody>" not in body and rows_of(body) == []


@pytest.mark.tc("TC-058")
def test_five_entries_are_listed_newest_first_with_time_actor_action_target_and_outcome() -> None:
    entry(at("2026-03-01 08:00:00"), "login_success", actor=11)
    entry(at("2026-03-02 09:30:00"), "item_create", actor=12, target_type="item", target_id=5)
    entry(at("2026-03-03 10:15:30"), "user_disable", actor=13, target_type="user", target_id=14)
    entry(at("2026-03-04 11:45:00"), "access_denied", actor=14, outcome="refused")
    entry(
        at("2026-03-05 23:00:01"),
        "first_admin_create",
        actor=None,
        actor_type="operator",
        target_type="user",
        target_id=1,
    )
    response = get(admin_client(make_admin()))
    body = response.content.decode()
    assert response.status_code == 200 and EMPTY not in body
    rows = rows_of(body)
    assert [row[1:] for row in rows] == [
        ["Operator", "first_admin_create", "user 1", "success"],
        ["User 14", "access_denied", "-", "refused"],
        ["User 13", "user_disable", "user 14", "success"],
        ["User 12", "item_create", "item 5", "success"],
        ["User 11", "login_success", "-", "success"],
    ]
    assert times_of(body) == [
        "2026-03-05T23:00:01Z",
        "2026-03-04T11:45:00Z",
        "2026-03-03T10:15:30Z",
        "2026-03-02T09:30:00Z",
        "2026-03-01T08:00:00Z",
    ]
    # NFR-012: the UTC value is also printed as visible text, not only in the attribute.
    assert "2026-03-05 23:00:01" in rows[0][0] and "UTC" in rows[0][0]
    assert re.findall(r'<th scope="col">([^<]+)</th>', body) == [
        "Time",
        "Actor",
        "Action",
        "Target",
        "Outcome",
    ]


@pytest.mark.tc("TC-326")
def test_the_date_range_the_action_and_the_page_are_validated_and_applied() -> None:
    entry(at("2026-03-10 23:59:59"), "login_success", actor=1)  # E1
    entry(at("2026-03-11 00:00:00"), "login_success", actor=2)  # E2
    entry(at("2026-03-11 12:00:00"), "user_create", actor=3)  # E3
    start = at("2026-01-01 00:00:00")
    for number in range(57):
        entry(start + timedelta(hours=number), "login_success", actor=100 + number)
    assert AuditLog.objects.count() == 60
    client = admin_client(make_admin())

    def actors(query: str) -> list[str]:
        response = get(client, query)
        assert response.status_code == 200, (query, response.status_code)
        return [row[1] for row in rows_of(response.content.decode())]

    a = actors("from=2026-03-11")
    assert "User 2" in a and "User 1" not in a and a == ["User 3", "User 2"]
    b = actors("to=2026-03-10")
    assert b[0] == "User 1" and "User 2" not in b and "User 3" not in b  # the whole `to` day
    assert len(b) == 50  # E1 and the newest 49 of the 57 older entries: page 1
    c = actors("to=2026-03-09")
    assert "User 1" not in c and "User 2" not in c and "User 3" not in c and len(c) == 50

    for query in ("from=2026-13-01", "from=11/03/2026", "action=no_such_action", "page=99"):
        response = get(client, query)
        body = response.content.decode()
        assert response.status_code == 400, query
        assert ERR_400 in body, query
        assert "<tbody>" not in body and "<time" not in body, query

    # Two pages exist for the 60 entries (50 a page), and the action filter narrows the list.
    first = rows_of(get(client).content.decode())
    second = rows_of(get(client, "page=2").content.decode())
    assert (len(first), len(second)) == (50, 10)
    assert actors("action=user_create") == ["User 3"]
    both = [row[1] for row in first + second]
    assert len(set(both)) == 60 and {"User 1", "User 2", "User 3"} <= set(both)


def test_the_viewer_is_for_an_admin_only() -> None:
    entry(at("2026-03-01 08:00:00"))
    for role in ("Reporter", "Triager"):
        response = get(signed_in_client(make_user(role), raise_request_exception=False))
        assert response.status_code == 403 and "<tbody>" not in response.content.decode()
    redirected = get(new_client())
    assert redirected.status_code == 302 and redirected["Location"].startswith("/login")


def test_a_refused_viewer_request_writes_one_access_denied_entry_and_shows_nothing() -> None:
    entry(at("2026-03-01 08:00:00"), "item_create")
    reporter = make_user("Reporter")
    response = get(signed_in_client(reporter, raise_request_exception=False))
    assert response.status_code == 403
    assert "item_create" not in response.content.decode()
    refusals = AuditLog.objects.filter(action="access_denied")
    assert [(row.actor_user_id, row.outcome) for row in refusals] == [(reporter.pk, "refused")]


def test_only_get_is_allowed() -> None:
    client = admin_client(make_admin())
    for method in ("post", "put", "delete"):
        assert getattr(client, method)(PATH).status_code == 405


def test_the_actor_is_an_internal_id_or_an_address_and_never_a_login_name() -> None:
    admin = make_admin()
    target = make_user("Reporter", prefix="target")
    entry(
        at("2026-03-01 08:00:00"),
        "user_disable",
        actor=int(admin.pk),
        target_type="user",
        target_id=int(target.pk),
    )
    entry(
        at("2026-03-02 08:00:00"),
        "login_failure",
        actor=None,
        actor_type="address",
        actor_address=bytes([203, 0, 113, 9]),
        outcome="refused",
        target_type="user",
        target_id=int(target.pk),
    )
    body = get(admin_client(admin)).content.decode()
    table = body.split("<tbody>", 1)[1]
    assert admin.login_name not in table and target.login_name not in table
    assert [row[1] for row in rows_of(body)] == ["Address 203.0.113.9", f"User {admin.pk}"]
    assert [row[3] for row in rows_of(body)] == [f"user {target.pk}", f"user {target.pk}"]


def test_the_page_never_shows_the_detail_column() -> None:
    entry(
        at("2026-03-01 08:00:00"),
        "item_edit",
        target_type="item",
        target_id=5,
        detail="title,description",
    )
    body = get(admin_client(make_admin())).content.decode()
    assert rows_of(body)[0][2] == "item_edit" and "title,description" not in body


def test_a_filter_from_after_to_lists_nothing_and_is_not_an_error() -> None:
    entry(at("2026-03-05 08:00:00"))
    response = get(admin_client(make_admin()), "from=2026-03-09&to=2026-03-01")
    assert response.status_code == 200 and EMPTY in response.content.decode()


def test_a_filter_with_no_match_on_page_one_shows_the_empty_message() -> None:
    entry(at("2026-03-05 08:00:00"), "login_success")
    response = get(admin_client(make_admin()), "action=user_create&page=1")
    assert response.status_code == 200 and EMPTY in response.content.decode()
    assert get(admin_client(make_admin()), "action=user_create&page=2").status_code == 400


@pytest.mark.parametrize(
    "query",
    ["page=0", "page=abc", "page=1&page=2", "from=2026-03-01&from=2026-03-02", "page=9999999"],
)
def test_a_bad_or_repeated_parameter_is_a_400(query: str) -> None:
    entry(at("2026-03-05 08:00:00"))
    assert get(admin_client(make_admin()), query).status_code == 400


def test_unknown_parameters_are_ignored() -> None:
    entry(at("2026-03-05 08:00:00"))
    response = get(admin_client(make_admin()), "q=anything&sort=asc&actor=1")
    assert response.status_code == 200 and len(rows_of(response.content.decode())) == 1


def test_an_htmx_refusal_is_the_notice_fragment() -> None:
    response = get(admin_client(make_admin()), "from=nope", HTTP_HX_REQUEST="true")
    assert response.status_code == 400 and response["X-Error-Fragment"] == "1"
    assert ERR_400 in response.content.decode()


def test_the_page_links_keep_the_filter_and_stay_inside_the_viewer() -> None:
    start = at("2026-03-01 00:00:00")
    for number in range(55):
        entry(start + timedelta(minutes=number), "login_success", actor=number + 1)
    client = admin_client(make_admin())
    first = get(client, "action=login_success&from=2026-03-01").content.decode()
    assert 'href="/manage/audit?from=2026-03-01&amp;action=login_success&amp;page=2"' in first
    assert "Older entries" in first and "Newer entries" not in first
    second = get(client, "action=login_success&from=2026-03-01&page=2").content.decode()
    assert "Newer entries" in second and "Older entries" not in second
    assert 'href="/manage/audit?from=2026-03-01&amp;action=login_success"' in second


def test_the_admin_menu_links_the_viewer_and_other_roles_do_not() -> None:
    admin_body = admin_client(make_admin()).get("/items/").content.decode()
    assert f'href="{PATH}"' in admin_body
    reporter = signed_in_client(make_user("Reporter"))
    assert PATH not in reporter.get("/items/").content.decode()


def test_the_viewer_answers_no_store() -> None:
    response = get(admin_client(make_admin()))
    assert "no-store" in response["Cache-Control"]
