"""Extra database tests of INC-02 (map to no TC): session store, rate counter, tokens, audit writer.

They need MariaDB, so they run in CI (CD-01) and are deselected locally with ``-m "not db"``.
All values are generated.
"""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

import pytest
from django.db import DatabaseError, connection, connections, transaction
from django.http import HttpResponse
from django.test import RequestFactory

import audit
from audit.models import AuditLog
from sessions_app import service
from sessions_app.middleware import REQUESTS_PER_MINUTE, RateLimitMiddleware
from sessions_app.models import ActionToken, Session
from sessions_app.store import SessionStore
from sessions_app.tokens import consume_token, issue_token
from tracker.errors import ConflictError

pytestmark = [pytest.mark.db, pytest.mark.django_db]

ADMIN = SimpleNamespace(pk=41, role="Admin", is_authenticated=True)
OTHER_ADMIN = SimpleNamespace(pk=42, role="Admin", is_authenticated=True)


def _new_store(**payload: Any) -> SessionStore:
    store = SessionStore()
    store.create()
    for key, value in payload.items():
        store[key] = value
    store.save()
    return store


def test_save_writes_payload_only_and_keeps_the_counter_columns() -> None:
    store = _new_store()
    Session.objects.filter(session_key=store.session_key).update(rate_minute=7, rate_count=9)
    store["x"] = "y"
    store.save()
    row = Session.objects.get(session_key=store.session_key)
    assert (row.rate_minute, row.rate_count) == (7, 9)
    assert SessionStore(store.session_key)["x"] == "y"


def test_user_id_column_follows_the_payload_and_anonymous_sessions_expire_sooner() -> None:
    anonymous = _new_store()
    signed_in = _new_store(uid=5, login_at=1)
    assert Session.objects.get(session_key=anonymous.session_key).user_id is None
    assert Session.objects.get(session_key=signed_in.session_key).user_id == 5
    short = Session.objects.get(session_key=anonymous.session_key).expire_date
    long = Session.objects.get(session_key=signed_in.session_key).expire_date
    assert long > short


def test_begin_session_cycles_the_key_and_revoke_helpers_delete_rows() -> None:
    request = RequestFactory().get("/")
    request.session = SessionStore()  # type: ignore[attr-defined]
    request.session.create()  # type: ignore[attr-defined]
    before = request.session.session_key  # type: ignore[attr-defined]
    service.begin_session(request, ADMIN)
    request.session.save()  # type: ignore[attr-defined]
    after = request.session.session_key  # type: ignore[attr-defined]
    assert after != before
    assert not Session.objects.filter(session_key=before).exists()
    assert Session.objects.get(session_key=after).user_id == ADMIN.pk
    other = _new_store(uid=ADMIN.pk, login_at=1)
    unrelated = _new_store(uid=OTHER_ADMIN.pk, login_at=1)
    assert service.revoke_others(ADMIN, after) == 1
    assert not Session.objects.filter(session_key=other.session_key).exists()
    assert Session.objects.filter(session_key=unrelated.session_key).exists()
    assert service.revoke_all(ADMIN) == 1
    assert not Session.objects.filter(session_key=after).exists()


def test_rate_counter_counts_every_request_and_refuses_the_301st(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("sessions_app.middleware._now", lambda: 1_700_000_000.0)  # one bucket
    store = _new_store()
    middleware = RateLimitMiddleware(lambda request: HttpResponse("ok"))
    statuses = []
    for _ in range(REQUESTS_PER_MINUTE + 1):
        request = RequestFactory().get("/")
        request.session = SessionStore(store.session_key)  # type: ignore[attr-defined]
        statuses.append(middleware(request).status_code)
    assert statuses[:REQUESTS_PER_MINUTE] == [200] * REQUESTS_PER_MINUTE
    assert statuses[REQUESTS_PER_MINUTE] == 429


def test_token_is_consumed_once_and_a_second_use_conflicts() -> None:
    value = issue_token(ADMIN, "disable", 9)
    assert ActionToken.objects.filter(user_id=ADMIN.pk, purpose="disable").count() == 1
    assert value not in {row.token_hash for row in ActionToken.objects.all()}  # only the hash
    consume_token(ADMIN, "disable", 9, value)
    with pytest.raises(ConflictError) as error:
        consume_token(ADMIN, "disable", 9, value)
    assert error.value.code == "confirm_expired"


def test_token_bound_to_user_purpose_and_target() -> None:
    value = issue_token(ADMIN, "disable", 9)
    for user, purpose, target in (
        (OTHER_ADMIN, "disable", 9),
        (ADMIN, "anonymise", 9),
        (ADMIN, "disable", 10),
    ):
        with pytest.raises(ConflictError):
            consume_token(user, purpose, target, value)
    consume_token(ADMIN, "disable", 9, value)


def test_new_issue_replaces_the_old_token_and_new_user_has_no_target() -> None:
    first = issue_token(ADMIN, "new_user", None)
    second = issue_token(ADMIN, "new_user", None)
    assert ActionToken.objects.filter(user_id=ADMIN.pk, purpose="new_user").count() == 1
    with pytest.raises(ConflictError) as error:
        consume_token(ADMIN, "new_user", None, first)
    assert error.value.code == "already_submitted"
    consume_token(ADMIN, "new_user", None, second)
    with pytest.raises(ValueError, match="target"):
        issue_token(ADMIN, "new_user", 3)
    with pytest.raises(ValueError, match="target"):
        issue_token(ADMIN, "disable", None)


def test_expired_token_is_refused() -> None:
    value = issue_token(ADMIN, "reset-mfa", 9)
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE `tracker_ops`.`action_token` SET created_at = DATE_SUB(created_at, "
            "INTERVAL 10 MINUTE), expires_at = DATE_SUB(expires_at, INTERVAL 10 MINUTE)"
        )
    with pytest.raises(ConflictError):
        consume_token(ADMIN, "reset-mfa", 9, value)


def test_rolled_back_action_restores_the_token() -> None:
    value = issue_token(ADMIN, "anonymise", 9)
    with pytest.raises(RuntimeError), transaction.atomic():
        consume_token(ADMIN, "anonymise", 9, value)
        raise RuntimeError("the action failed after the consume")
    consume_token(ADMIN, "anonymise", 9, value)


def test_audit_record_stores_internal_ids_and_refuses_free_text() -> None:
    audit.record("item_edit", ADMIN, ("item", 12), detail=["title", "description"])
    audit.record("login_failure", audit.ADDRESS, ("user", 3), "refused", address="203.0.113.7")
    audit.record("first_admin_create", audit.OPERATOR, ("user", 3))
    rows = {row.action: row for row in AuditLog.objects.all()}
    assert rows["item_edit"].actor_user_id == ADMIN.pk
    assert rows["item_edit"].detail == "title,description"
    assert bytes(rows["login_failure"].actor_address) == bytes([203, 0, 113, 7])
    assert rows["first_admin_create"].actor_type == "operator"
    with pytest.raises(ValueError, match="allowlisted"):
        audit.record("item_edit", ADMIN, ("item", 12), detail=["Fix the login for anna"])
    with pytest.raises(ValueError, match="unknown audit action"):
        audit.record("made_up", ADMIN)
    with pytest.raises(ValueError, match="address"):
        audit.record("item_edit", ADMIN, address="203.0.113.7")
    with pytest.raises(ValueError, match="address"):
        audit.record("login_failure", ADMIN)


def test_the_database_refuses_an_address_on_the_wrong_action() -> None:
    with (
        pytest.raises(DatabaseError, match="ck_audit_address_only"),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute(
            "INSERT INTO `tracker_audit`.`audit_log` "
            "(actor_type, actor_address, action, outcome) "
            "VALUES ('address', %s, 'item_edit', 'success')",
            [bytes([1, 2, 3, 4])],
        )


@pytest.mark.django_db(transaction=True)
def test_refusal_event_survives_the_rollback_of_the_request_transaction() -> None:
    before = AuditLog.objects.filter(action="access_denied").count()
    with pytest.raises(RuntimeError), transaction.atomic():
        assert audit.record_after_refusal("access_denied", ADMIN, ("item", 4)) is True
        raise RuntimeError("the request failed")
    assert AuditLog.objects.filter(action="access_denied").count() == before + 1


def test_a_refusal_that_cannot_be_written_is_reported_not_raised() -> None:
    assert audit.record_after_refusal("made_up", ADMIN) is False


@pytest.mark.django_db(transaction=True)
def test_two_concurrent_consumes_let_exactly_one_through() -> None:
    value = issue_token(ADMIN, "reset-password", 9)
    results: list[str] = []
    barrier = threading.Barrier(2)

    def attempt() -> None:
        try:
            barrier.wait(timeout=10)
            with transaction.atomic():
                consume_token(ADMIN, "reset-password", 9, value)
            results.append("ok")
        except (ConflictError, DatabaseError):
            results.append("conflict")
        finally:
            connections.close_all()

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(results) == ["conflict", "ok"]
