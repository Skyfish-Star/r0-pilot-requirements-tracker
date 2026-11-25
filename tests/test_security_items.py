"""Phase 5 security tests of the item routes (batch 2).

TC-075, TC-077, TC-080, TC-081, TC-082, TC-083, TC-227 and TC-316. Each test sends the requests
an attacker or a careless client would send straight at the route, without the form: another
user's item, a role without the right, an unknown ID, a forged extra field, a malformed or stale
version. A refusal must change nothing the user could see: the item row stays identical, and the
only audit entries are the ``access_denied`` ones the refusals write (TC-319).

They need MariaDB, so they run in CI (CD-01) and are deselected locally with ``-m "not db"``.
Every value is generated. ``urls_accounts`` is the real URL configuration plus one test route.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from accounts.models import User
from accounts_support import make_user, new_client, signed_in_client, text
from admin_support import make_admin
from attachments.models import Attachment, UploadAttempt
from audit.models import AuditLog
from items.models import Item
from items_support import capture, edit, ensure_levels, make_item, snapshot
from tracker.errors import MESSAGES
from tracker.messages import fill

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
    pytest.mark.urls("urls_accounts"),
]

STATUSES = ("New", "In progress", "Ready for testing", "Completed")
# The transition table (REQ-019 to REQ-025) as pairs for staff; the assignee has the one move
# In progress -> Ready for testing (REQ-021); the reporter has none.
STAFF_PAIRS = {
    ("New", "In progress"),
    ("In progress", "Ready for testing"),
    ("Ready for testing", "Completed"),
    ("Ready for testing", "In progress"),
    ("Completed", "New"),
}
ASSIGNEE_PAIRS = {("In progress", "Ready for testing")}
TRANSITION_REFUSED = text("msg.transition_refused")
ERR_403 = MESSAGES["msg.err_403"]
ERR_400 = MESSAGES["msg.err_400"]


@pytest.fixture(autouse=True)
def priority_levels(transactional_db: None) -> None:
    ensure_levels()


def client_for(user: User, **kwargs: Any) -> Client:
    return signed_in_client(user, raise_request_exception=False, **kwargs)


def reporter(prefix: str = "rep") -> User:
    return make_user("Reporter", prefix=prefix)


def triager(prefix: str = "tri") -> User:
    return make_user("Triager", prefix=prefix)


def body_of(response: Any) -> str:
    return str(response.content.decode())


def access_denied() -> int:
    return AuditLog.objects.filter(action="access_denied").count()


def stored_counts() -> tuple[int, int, int]:
    return Item.objects.count(), Attachment.objects.count(), UploadAttempt.objects.count()


def version_of(item: Item) -> str:
    return str(Item.objects.get(pk=item.pk).version)


def action_requests(item: Item, user: User) -> list[tuple[str, dict[str, str]]]:
    """The five direct action POSTs for an item, each with the stored (current) version."""
    version = version_of(item)
    return [
        ("priority", {"priority": "High", "version": version}),
        ("rank", {"position": "1", "version": version}),
        ("move", {"direction": "up", "version": version}),
        ("status", {"to": "In progress", "version": version}),
        ("assignee", {"assignee": str(user.pk), "version": version}),
    ]


# --- TC-075 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-075")
def test_a_reporter_cannot_change_priority_rank_status_or_assignee_directly() -> None:
    rep, other = reporter(), reporter("other")
    own = make_item(rep, status="New")
    foreign = make_item(other, status="New")
    client = client_for(rep)
    before = {item.pk: snapshot(item) for item in (own, foreign)}
    counts = stored_counts()
    denied_before = access_denied()

    answers = []
    for item in (own, foreign):
        for route, data in action_requests(item, rep):
            response = client.post(f"/items/{item.pk}/{route}", data)
            answers.append((item.pk, route, response.status_code))
            assert ERR_403 in body_of(response) or TRANSITION_REFUSED in body_of(response)
    assert [status for _, _, status in answers] == [403] * 10, answers
    assert {item.pk: snapshot(item) for item in (own, foreign)} == before
    assert stored_counts() == counts
    assert access_denied() == denied_before + 10  # one refusal entry per request, nothing else
    assert (
        set(AuditLog.objects.exclude(action="access_denied").values_list("action", flat=True))
        == set()
    )


# --- TC-077 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-077")
def test_the_assignee_cannot_change_priority_rank_assignee_or_edit_a_completed_item() -> None:
    asg = reporter("asg")
    owner = reporter("owner")
    in_progress = make_item(owner, status="In progress", assignee=asg, description="kept text")
    completed = make_item(owner, status="Completed", assignee=asg, description="kept text")
    client = client_for(asg)
    before = {item.pk: snapshot(item) for item in (in_progress, completed)}
    counts = stored_counts()

    version = version_of(in_progress)
    refused = [
        client.post(f"/items/{in_progress.pk}/priority", {"priority": "High", "version": version}),
        client.post(f"/items/{in_progress.pk}/rank", {"position": "1", "version": version}),
        client.post(
            f"/items/{in_progress.pk}/assignee", {"assignee": str(owner.pk), "version": version}
        ),
        edit(client, completed, description="changed by the assignee"),
    ]
    assert [r.status_code for r in refused] == [403, 403, 403, 403]
    assert client.get(f"/items/{completed.pk}/edit").status_code == 403
    assert {item.pk: snapshot(item) for item in (in_progress, completed)} == before
    assert stored_counts() == counts
    # The control: what the assignee may do on the same item still works.
    assert edit(client, in_progress, description="the assignee's own change").status_code == 302


# --- TC-080 and TC-081 -------------------------------------------------------------------------


def _items_by_status(owner: User, assignee: User) -> dict[str, Item]:
    return {status: make_item(owner, status=status, assignee=assignee) for status in STATUSES}


@pytest.mark.tc("TC-080")
def test_every_status_pair_outside_the_table_is_403_for_every_role() -> None:
    """The table is per role. A role with no move at all gets the policy 403 (``msg.err_403``,
    CD-07); a role with some move gets 403 ``msg.transition_refused`` for the others."""
    owner, asg = reporter("owner"), reporter("asg")
    roles = {
        "reporter": (owner, set()),
        "assignee": (asg, ASSIGNEE_PAIRS),
        "triager": (triager(), STAFF_PAIRS),
        "admin": (make_admin(), STAFF_PAIRS),
    }
    items = _items_by_status(owner, asg)
    before = {status: snapshot(item) for status, item in items.items()}
    denied_before = access_denied()
    sent = 0
    for name, (user, allowed) in roles.items():
        client = client_for(user)
        for start in STATUSES:
            has_a_move = any(pair[0] == start for pair in allowed)
            for target in STATUSES:
                if (start, target) in allowed:
                    continue
                item = items[start]
                response = client.post(
                    f"/items/{item.pk}/status", {"to": target, "version": version_of(item)}
                )
                sent += 1
                assert response.status_code == 403, (name, start, target)
                expected = TRANSITION_REFUSED if has_a_move else ERR_403
                assert expected in body_of(response), (name, start, target)
    assert sent == 4 * 16 - len(ASSIGNEE_PAIRS) - 2 * len(STAFF_PAIRS)
    assert {status: snapshot(item) for status, item in items.items()} == before
    assert access_denied() == denied_before + sent

    # The allowed pairs of the staff roles succeed (the table is not simply closed).
    for name in ("triager", "admin"):
        client = client_for(roles[name][0])
        for start, target in sorted(STAFF_PAIRS):
            fresh = make_item(owner, status=start)
            response = client.post(
                f"/items/{fresh.pk}/status", {"to": target, "version": version_of(fresh)}
            )
            assert response.status_code == 302, (name, start, target)
            assert Item.objects.get(pk=fresh.pk).status == target
    one_move = make_item(owner, status="In progress", assignee=asg)
    assert (
        client_for(asg)
        .post(f"/items/{one_move.pk}/status", {"to": "Ready for testing", "version": "1"})
        .status_code
        == 302
    )


@pytest.mark.tc("TC-081")
def test_a_reporter_and_an_assignee_cannot_send_an_item_back_or_reopen_it() -> None:
    rep, asg = reporter(), reporter("asg")
    ready = make_item(rep, status="Ready for testing", assignee=asg)
    done = make_item(rep, status="Completed", assignee=asg)
    before = {item.pk: snapshot(item) for item in (ready, done)}
    for user in (rep, asg):
        client = client_for(user)
        back = client.post(
            f"/items/{ready.pk}/status", {"to": "In progress", "version": version_of(ready)}
        )
        reopen = client.post(f"/items/{done.pk}/status", {"to": "New", "version": version_of(done)})
        assert (back.status_code, reopen.status_code) == (403, 403)
    assert {item.pk: snapshot(item) for item in (ready, done)} == before


# --- TC-082 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-082")
def test_every_invalid_input_names_its_field_or_is_a_400() -> None:
    owner = reporter()
    tri = triager()
    level = [make_item(owner, priority="Medium", title=f"level item {n}") for n in range(3)]
    item = level[0]
    client = client_for(tri)
    before = {i.pk: snapshot(i) for i in level}
    count = Item.objects.count()
    entries = AuditLog.objects.count()
    version = version_of(item)

    # (a) to (c): the capture form re-renders with the field named and nothing is stored.
    for overrides, message in (
        ({"priority": "Urgent"}, fill("msg.field_required", field="Priority")),
        ({"type": "task"}, fill("msg.field_required", field="Type")),
        ({"title": "t" * 201}, fill("msg.field_too_long", field="Title", n=200)),
    ):
        response = capture(client, **overrides)
        assert response.status_code == 200, overrides
        assert message in body_of(response), overrides
        assert Item.objects.count() == count, overrides

    # (d) to (j): a 400 and the item is unchanged.
    sent = [
        client.post(f"/items/{item.pk}/priority", {"priority": "Urgent", "version": version}),
        client.post(f"/items/{item.pk}/status", {"to": "Done", "version": version}),
        client.get("/?status=Done"),
        client.get("/?type=task"),
        client.post(f"/items/{item.pk}/rank", {"position": "0", "version": version}),
        client.post(f"/items/{item.pk}/rank", {"position": "4", "version": version}),  # n + 1
        client.post(f"/items/{item.pk}/move", {"direction": "sideways", "version": version}),
    ]
    assert [r.status_code for r in sent] == [400] * 7
    assert all(ERR_400 in body_of(r) for r in sent)
    assert {i.pk: snapshot(i) for i in level} == before
    assert Item.objects.count() == count and AuditLog.objects.count() == entries


# --- TC-083 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-083")
def test_extra_fields_are_ignored_and_a_reporter_cannot_create_an_admin() -> None:
    rep, other = reporter(), reporter("other")
    make_item(other, priority="Medium")  # the level already has one item: the new one is rank 2
    client = client_for(rep)
    forged = {
        "reporter": str(other.pk),
        "reporter_id": str(other.pk),
        "status": "Completed",
        "level_rank": "1",
        "rank": "1",
        "role": "Admin",
        "created_at": "2001-01-01T00:00:00Z",
        "updated_at": "2001-01-01T00:00:00Z",
        "version": "99",
    }
    now = datetime.now(UTC)
    response = capture(client, title="forged capture", priority="Medium", **forged)
    assert response.status_code == 302
    created = Item.objects.get(title="forged capture")
    assert (created.reporter_id, created.status, created.level_rank) == (rep.pk, "New", 2)
    assert created.version == 1
    assert abs(created.created_at - now) < timedelta(minutes=5)
    assert abs(created.updated_at - now) < timedelta(minutes=5)

    own = make_item(rep, status="New", title="own item")
    ranked = Item.objects.get(pk=own.pk)
    response = edit(
        client, own, title="own item, edited", **{**forged, "version": str(own.version)}
    )
    assert response.status_code == 302
    after = Item.objects.get(pk=own.pk)
    assert after.title == "own item, edited"
    assert (after.reporter_id, after.status, after.level_rank) == (
        rep.pk,
        "New",
        ranked.level_rank,
    )
    assert after.created_at == ranked.created_at
    assert after.updated_at > ranked.updated_at
    assert abs(after.updated_at - now) < timedelta(minutes=5)

    # The user routes with role=Admin: refused, no account created, no role changed.
    accounts = User.objects.count()
    created_form = client.post(
        "/manage/users/new",
        {"login_name": "forged_admin", "display_name": "Forged", "role": "Admin"},
    )
    changed = client.post(f"/manage/users/{rep.pk}/role", {"role": "Admin"})
    assert (created_form.status_code, changed.status_code) == (403, 403)
    assert User.objects.count() == accounts
    assert User.objects.get(pk=rep.pk).role == "Reporter"
    assert not User.objects.filter(login_name="forged_admin").exists()


# --- TC-227 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-227")
def test_nine_routes_for_an_unknown_item_answer_404() -> None:
    admin = make_admin()
    client = client_for(admin)
    before_counts = stored_counts()
    entries = AuditLog.objects.count()
    missing = 999_999
    assert not Item.objects.filter(pk=missing).exists()
    upload = SimpleUploadedFile("a.png", b"\x89PNG\r\n\x1a\n generated", "image/png")
    edit_form = {"title": "t", "description": "d", "type": "requirement", "version": "1"}
    responses = [
        ("GET /items/N/", client.get(f"/items/{missing}/")),
        ("GET edit", client.get(f"/items/{missing}/edit")),
        ("POST edit", client.post(f"/items/{missing}/edit", edit_form)),
        (
            "POST status",
            client.post(f"/items/{missing}/status", {"to": "In progress", "version": "1"}),
        ),
        (
            "POST priority",
            client.post(f"/items/{missing}/priority", {"priority": "High", "version": "1"}),
        ),
        (
            "POST assignee",
            client.post(f"/items/{missing}/assignee", {"assignee": str(admin.pk), "version": "1"}),
        ),
        ("POST rank", client.post(f"/items/{missing}/rank", {"position": "1", "version": "1"})),
        ("POST move", client.post(f"/items/{missing}/move", {"direction": "up", "version": "1"})),
        ("POST attachments", client.post(f"/items/{missing}/attachments", {"file": upload})),
    ]
    assert len(responses) == 9
    assert {label: r.status_code for label, r in responses} == {
        label: 404 for label, _ in responses
    }
    assert stored_counts() == before_counts
    assert AuditLog.objects.count() == entries


# --- TC-316 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-316")
def test_the_check_order_authentication_lookup_policy_input_version() -> None:
    """Seven requests in the order of the TC. Every answer is collected before any is judged, so a
    deviation at one step does not hide the other six."""
    owner, rep, tri = reporter("owner"), reporter(), triager()
    item = make_item(owner, status="New")
    Item.objects.filter(pk=item.pk).update(version=2)  # v = 2, so v minus 1 is a valid number
    v = 2
    before = snapshot(item)
    entries = AuditLog.objects.exclude(action="access_denied").count()
    path = f"/items/{item.pk}/status"
    admin = make_admin()

    answers: list[Any] = []
    answers.append(new_client().post("/items/999999/status", {"to": "Done"}))
    answers.append(client_for(admin).post("/items/999999/status", {"to": "Done", "version": "abc"}))
    answers.append(client_for(rep).post(path, {"to": "Done", "version": "abc"}))
    tri_client = client_for(tri)
    # Step 4: VD-06 reads the TC's 403 as 400. A malformed version is invalid input, and input
    # validation comes before the state checks (the transition table).
    answers.append(tri_client.post(path, {"to": "Completed", "version": "abc"}))
    answers.append(tri_client.post(path, {"to": "Done", "version": str(v - 1)}))
    answers.append(tri_client.post(path, {"to": "In progress", "version": str(v - 1)}))
    unchanged_after_six = snapshot(item)
    answers.append(tri_client.post(path, {"to": "In progress", "version": str(v)}))

    codes = [r.status_code for r in answers]
    assert answers[0]["Location"].startswith("/login")
    assert codes == [302, 404, 403, 400, 400, 409, 302], codes  # step 4 is 400 under VD-06
    assert unchanged_after_six == before
    assert Item.objects.get(pk=item.pk).status == "In progress"
    assert AuditLog.objects.exclude(action="access_denied").count() == entries + 1
