"""CD-08: a session deleted while its own request runs is already ended (TC-338, SD-04).

``SessionStore.save()`` runs on every request (``SESSION_SAVE_EVERY_REQUEST``). When another
request revoked the session meanwhile, the update finds no row: the save is skipped, nothing is
re-created and the request keeps its own answer. The database tests run in CI (CD-01); the unit
test runs locally.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.test import Client

import sessions_app.store as store_module
from accounts.models import User
from accounts_support import make_user, session_for, signed_in_client
from items_support import ensure_levels, make_item
from sessions_app.models import Session
from sessions_app.store import SessionStore


class _Rows:
    """Stands in for a queryset whose update matches ``matched`` rows."""

    def __init__(self, matched: int) -> None:
        self.matched = matched

    def update(self, **values: Any) -> int:
        return self.matched


class _FakeSession:
    """Stands in for the ``Session`` model: records any attempt to create a row."""

    created: list[dict[str, Any]]

    def __init__(self, matched: int) -> None:
        self.created = []
        self.objects = self
        self._matched = matched

    def filter(self, **kwargs: Any) -> _Rows:
        return _Rows(self._matched)

    def create(self, **kwargs: Any) -> None:
        self.created.append(kwargs)


def test_an_update_that_finds_no_row_is_skipped_and_never_creates_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeSession(matched=0)
    monkeypatch.setattr(store_module, "Session", fake)
    store = SessionStore("a" * 32)
    store._session_cache = {"x": "y"}  # already loaded: no read of the (fake) table
    store.save()  # no UpdateError, no SessionInterrupted
    assert fake.created == []


def test_an_update_that_finds_the_row_does_not_create_one(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeSession(matched=1)
    monkeypatch.setattr(store_module, "Session", fake)
    store = SessionStore("b" * 32)
    store._session_cache = {"x": "y"}  # already loaded: no read of the (fake) table
    store.save()
    assert fake.created == []


@pytest.mark.db
@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("clean_ops_tables")
def test_a_live_session_is_still_updated_by_a_normal_save() -> None:
    store = SessionStore()
    store.create()
    store["x"] = "one"
    store.save()
    store["x"] = "two"
    store.save()
    assert SessionStore(store.session_key)["x"] == "two"
    assert Session.objects.filter(session_key=store.session_key).count() == 1


@pytest.mark.db
@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("clean_ops_tables")
def test_a_save_after_the_row_was_deleted_neither_raises_nor_re_creates_it() -> None:
    store = SessionStore()
    store.create()
    store["x"] = "one"
    store.save()
    Session.objects.filter(session_key=store.session_key).delete()
    store["x"] = "two"
    store.save()
    assert not Session.objects.filter(session_key=store.session_key).exists()


@pytest.mark.db
@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("clean_ops_tables")
@pytest.mark.urls("urls_accounts")
def test_a_session_revoked_during_the_request_keeps_the_answer_and_stays_gone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ensure_levels()
    user: User = make_user("Reporter", prefix="rev")
    make_item(user)
    key = session_for(user)
    client: Client = signed_in_client(user, key=key, raise_request_exception=False)

    import items.views as views

    real_render = views.render

    def revoked_before_the_view_returns(*args: Any, **kwargs: Any) -> Any:
        # authentication and policy passed; another request now ends this session
        Session.objects.filter(session_key=key).delete()
        return real_render(*args, **kwargs)

    monkeypatch.setattr(views, "render", revoked_before_the_view_returns)
    response = client.get("/items/")
    monkeypatch.undo()
    assert response.status_code == 200  # the view's own response, not a generic 400
    assert not Session.objects.filter(session_key=key).exists()
    after = client.get("/items/")
    assert after.status_code == 302 and after["Location"].startswith("/login")
    assert not Session.objects.filter(session_key=key).exists()
