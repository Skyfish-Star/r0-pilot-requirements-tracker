"""Extra tests of INC-02 that need no database (map to no TC): deny-by-default, the login
redirect of ``@policy``, the 403 audit marker and the absolute session timeout.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.test import Client, RequestFactory
from django.urls import path

from policy import policy
from policy.middleware import PUBLIC_VIEW_NAMES, is_declared, iter_views
from sessions_app import middleware as session_middleware
from sessions_app.middleware import ABSOLUTE_LIFETIME_SECONDS, AbsoluteTimeoutMiddleware
from tracker import errors
from tracker.urls import urlpatterns as project_urlpatterns

pytestmark = pytest.mark.urls(__name__)


@transaction.non_atomic_requests
def _undeclared(request: HttpRequest) -> HttpResponse:
    return HttpResponse("secret")


@policy("view_items")
@transaction.non_atomic_requests
def _declared(request: HttpRequest) -> HttpResponse:
    return HttpResponse("list")


@transaction.non_atomic_requests
def _public(request: HttpRequest) -> HttpResponse:
    return HttpResponse("login page")


urlpatterns = [
    path("undeclared", _undeclared, name="undeclared"),
    path("items/", _declared, name="items"),
    path("login", _public, name="login"),
]


def test_every_view_of_the_project_is_declared_or_public() -> None:
    undeclared = [
        name
        for name, view in iter_views(list(project_urlpatterns))
        if not is_declared(view) and name not in PUBLIC_VIEW_NAMES
    ]
    assert undeclared == []


def test_enumeration_finds_the_undeclared_view_of_this_module() -> None:
    from django.urls import get_resolver

    undeclared = [
        name
        for name, view in iter_views(list(get_resolver().url_patterns))
        if not is_declared(view) and name not in PUBLIC_VIEW_NAMES
    ]
    assert undeclared == ["undeclared"]


def test_undeclared_view_is_refused_with_403() -> None:
    response = Client().get("/undeclared", secure=True)
    assert response.status_code == 403
    assert b"secret" not in response.content


def test_public_view_needs_no_declaration() -> None:
    assert Client().get("/login", secure=True).status_code == 200


COOKIE = "__Host-sessionid"


def _with_cookie(request: Any, session: Any) -> Any:
    """A request that carries the session cookie and the given session object (D-17, VD-17)."""
    request.COOKIES[COOKIE] = "stale-or-live-key"
    request.session = session
    return request


def _stale(request: Any) -> Any:
    """The cookie was sent and the store found no live row: ``load`` left no session key."""
    return _with_cookie(request, _FakeSession({}, key=None))


def test_anonymous_request_is_redirected_to_login_with_the_page_as_next() -> None:
    # D-17 / VD-17: a stale session cookie (the expired case); no database needed (fake session)
    response = _declared(_stale(RequestFactory().get("/items/")))
    assert response.status_code == 302
    assert response["Location"] == "/login?next=%2Fitems%2F&reason=session_expired"


def test_first_visit_without_a_session_cookie_gets_next_and_no_reason() -> None:
    """D-17 / VD-17 (REQ-057): no cookie at all, so no session-expired notice."""
    response = Client().get("/items/", secure=True)
    assert response.status_code == 302
    assert response["Location"] == "/login?next=%2Fitems%2F"
    assert COOKIE not in response.cookies  # reading the session created nothing


def test_anonymous_htmx_request_gets_401_with_hx_redirect() -> None:
    response = Client().get("/items/", secure=True, HTTP_HX_REQUEST="true")
    assert response.status_code == 401
    assert response["HX-Redirect"].startswith("/login")
    # D-17 / VD-17: a first visit (no cookie) carries no reason
    assert response["HX-Redirect"] == "/login?next=%2Fitems%2F"


def test_htmx_request_with_a_stale_session_cookie_gets_401_and_the_reason() -> None:
    """D-17 / VD-17 (REQ-057)."""
    request = _stale(RequestFactory().get("/items/", HTTP_HX_REQUEST="true"))
    response = _declared(request)
    assert response.status_code == 401
    assert response["HX-Redirect"] == "/login?next=%2Fitems%2F&reason=session_expired"


def test_a_live_anonymous_session_gets_no_reason() -> None:
    """D-17 / VD-17: the login page's session (CSRF token) is live, so the visit is not expiry."""
    request = _with_cookie(RequestFactory().get("/items/"), _FakeSession({}, key="live"))
    assert _declared(request)["Location"] == "/login?next=%2Fitems%2F"
    htmx = _with_cookie(
        RequestFactory().get("/items/", HTTP_HX_REQUEST="true"), _FakeSession({}, key="live")
    )
    assert _declared(htmx)["HX-Redirect"] == "/login?next=%2Fitems%2F"


def test_a_session_ended_by_the_server_in_the_same_request_gets_the_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D-17 / VD-17: the absolute timeout flushes the session, the cookie was sent."""

    class Flushable(_FakeSession):
        def flush(self) -> None:
            super().flush()
            self.session_key = None  # as SessionBase.flush leaves it

    login_at = 1_700_000_000
    monkeypatch.setattr(
        session_middleware, "_now", lambda: login_at + ABSOLUTE_LIFETIME_SECONDS + 1
    )
    session = Flushable({"uid": 1, "login_at": login_at})
    request = _with_cookie(RequestFactory().get("/items/"), session)
    response = AbsoluteTimeoutMiddleware(lambda req: _declared(req))(request)
    assert session.flushed
    assert response["Location"] == "/login?next=%2Fitems%2F&reason=session_expired"


def test_post_redirect_uses_the_page_named_by_hx_current_url_after_safe_next() -> None:
    good = _stale(
        RequestFactory().post("/items/", HTTP_HX_CURRENT_URL="https://testserver/items/?status=New")
    )
    assert _declared(good)["Location"] == (
        "/login?next=%2Fitems%2F%3Fstatus%3DNew&reason=session_expired"
    )
    evil = _stale(RequestFactory().post("/items/", HTTP_HX_CURRENT_URL="https://evil.example//x"))
    response = _declared(evil)
    assert response.status_code == 302
    assert response["Location"] == "/login?reason=session_expired"
    # D-17 / VD-17: the same posts without a session cookie carry no reason
    plain = RequestFactory().post("/items/", HTTP_HX_CURRENT_URL="https://evil.example//x")
    assert _declared(plain)["Location"] == "/login"


def test_signed_in_refusal_is_marked_for_the_403_handler_and_audited_there(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    @policy("manage_users")
    def view(request: Any) -> HttpResponse:
        raise AssertionError("the view must not run")

    user = SimpleNamespace(pk=3, role="Reporter", is_authenticated=True)
    request = RequestFactory().get("/manage/users/")
    request.user = user  # type: ignore[assignment]
    with pytest.raises(PermissionDenied):
        view(request)
    recorded: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        "audit.writer.record_after_refusal", lambda *args, **kwargs: recorded.append(args)
    )
    assert errors.handler403(request).status_code == 403
    assert recorded == [("access_denied", user, None)]


def test_anonymous_403_and_csrf_failure_write_no_audit_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded: list[Any] = []
    monkeypatch.setattr("audit.writer.record_after_refusal", lambda *a, **k: recorded.append(a))
    request = RequestFactory().get("/x")
    assert errors.csrf_failure(request, "CSRF token missing").status_code == 403
    assert recorded == []


class _FakeSession:
    def __init__(self, data: dict[str, Any], key: str | None = "k") -> None:
        self.data = data
        self.session_key = key
        self.flushed = False

    def get(self, name: str, default: Any = None) -> Any:
        return self.data.get(name, default)

    def flush(self) -> None:
        self.flushed = True
        self.data.clear()


def _run_absolute(session: _FakeSession, now: float, monkeypatch: pytest.MonkeyPatch) -> bool:
    monkeypatch.setattr(session_middleware, "_now", lambda: now)
    request = RequestFactory().get("/")
    request.session = session  # type: ignore[attr-defined]
    AbsoluteTimeoutMiddleware(lambda req: HttpResponse("ok"))(request)
    return session.flushed


def test_session_ends_twelve_hours_after_login(monkeypatch: pytest.MonkeyPatch) -> None:
    login_at = 1_700_000_000
    inside = _FakeSession({"uid": 1, "login_at": login_at})
    assert not _run_absolute(inside, login_at + ABSOLUTE_LIFETIME_SECONDS, monkeypatch)
    beyond = _FakeSession({"uid": 1, "login_at": login_at})
    assert _run_absolute(beyond, login_at + ABSOLUTE_LIFETIME_SECONDS + 1, monkeypatch)


def test_signed_in_session_without_a_login_time_is_ended(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run_absolute(_FakeSession({"uid": 1}), 1_700_000_000, monkeypatch)
    assert not _run_absolute(_FakeSession({}), 1_700_000_000, monkeypatch)
