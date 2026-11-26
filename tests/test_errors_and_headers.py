"""Smoke tests of error pages, notice fragments, 409 conflicts, headers and /healthz (MOD-001).

Extra tests that map to no TC. They need no database: the test views are non-atomic.
"""

from __future__ import annotations

from typing import Any
from wsgiref.util import setup_testing_defaults

import pytest
from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.test import Client
from django.urls import path

from tracker.errors import ConflictError, conflict_messages, handler503
from tracker.urls import handler400, handler403, handler404, handler500  # noqa: F401
from tracker.wsgi import application

pytestmark = pytest.mark.urls(__name__)


@pytest.fixture(autouse=True)
def _views_without_policy(settings: Any) -> None:
    """These smoke views test headers and error pages; they carry no ``@policy`` declaration."""
    settings.MIDDLEWARE = [m for m in settings.MIDDLEWARE if "DenyByDefault" not in m]


@transaction.non_atomic_requests
def _conflict(request: HttpRequest, code: str) -> HttpResponse:
    raise ConflictError(code)


@transaction.non_atomic_requests
def _fine(request: HttpRequest) -> HttpResponse:
    return HttpResponse("fine")


@transaction.non_atomic_requests
def _sandboxed(request: HttpRequest) -> HttpResponse:
    response = HttpResponse("img")
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response


@transaction.non_atomic_requests
def _restore(request: HttpRequest) -> HttpResponse:
    request.tracker_restore_gate = True  # type: ignore[attr-defined]
    return handler503(request)


@transaction.non_atomic_requests
def _other503(request: HttpRequest) -> HttpResponse:
    return handler503(request)


urlpatterns = [
    path("conflict/<code>", _conflict),
    path("fine", _fine),
    path("sandboxed", _sandboxed),
    path("restore", _restore),
    path("other503", _other503),
]

HTMX = {"HTTP_HX_REQUEST": "true"}


def test_404_page_has_generic_text_error_id_and_fixed_headers() -> None:
    response = Client().get("/missing", secure=True)
    body = response.content.decode()
    assert response.status_code == 404
    assert "This page or item does not exist." in body
    assert "Error ID:" in body
    assert "Traceback" not in body
    assert response["Content-Security-Policy"].startswith("default-src 'self'; script-src 'self'")
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Referrer-Policy"] == "same-origin"
    assert response["Strict-Transport-Security"].startswith("max-age=31536000")


def test_htmx_refusal_is_a_notice_fragment_with_the_marker_header() -> None:
    response = Client().get("/missing", secure=True, **HTMX)
    assert response.status_code == 404
    assert response["X-Error-Fragment"] == "1"
    body = response.content.decode()
    assert body.startswith('<div id="notice-area"')
    assert "<html" not in body


@pytest.mark.parametrize("code", sorted(conflict_messages))
def test_conflict_error_renders_409_with_the_fixed_text(code: str) -> None:
    response = Client().get(f"/conflict/{code}", secure=True)
    assert response.status_code == 409
    assert conflict_messages[code] in response.content.decode()
    assert response["Cache-Control"] == "no-store"


def test_conflict_error_rejects_an_unknown_code() -> None:
    with pytest.raises(ValueError, match="unknown conflict code"):
        ConflictError("made_up")


def test_bad_host_gets_400() -> None:
    response = Client().get("/fine", secure=True, HTTP_HOST="evil.invalid")
    assert response.status_code == 400
    assert response["Content-Security-Policy"]


def test_plain_http_is_redirected_to_https() -> None:
    response = Client().get("/fine")
    assert response.status_code == 301
    assert response["Location"].startswith("https://")


def test_view_csp_is_not_overwritten() -> None:
    response = Client().get("/sandboxed", secure=True)
    assert response["Content-Security-Policy"] == "default-src 'none'; sandbox"


def test_503_text_follows_the_restore_marker_only() -> None:
    restore = Client().get("/restore", secure=True)
    other = Client().get("/other503", secure=True, HTTP_X_RESTORE="1")
    assert restore.status_code == other.status_code == 503
    assert "while it is being restored" in restore.content.decode()
    assert "not available right now" in other.content.decode()


def test_static_files_carry_the_fixed_headers() -> None:
    response = Client().get("/static/css/app.css", secure=True)
    assert response.status_code == 200
    assert response["Content-Security-Policy"].startswith("default-src 'self'")
    assert response["X-Content-Type-Options"] == "nosniff"


def _wsgi(method: str, target: str, host: str) -> tuple[str, bytes]:
    environ: dict[str, object] = {"REQUEST_METHOD": method, "PATH_INFO": target, "HTTP_HOST": host}
    setup_testing_defaults(environ)
    captured: list[str] = []

    def start_response(status: str, headers: list[tuple[str, str]], exc_info: object = None):
        captured.append(status)
        return lambda data: None

    body = b"".join(application(environ, start_response))
    return captured[0], body


def test_healthz_answers_ok_for_any_host_before_the_host_check() -> None:
    assert _wsgi("GET", "/healthz", "not-allowed.invalid") == ("200 OK", b"ok")
    assert _wsgi("HEAD", "/healthz", "not-allowed.invalid") == ("200 OK", b"")


@pytest.mark.tc("TC-086")
def test_static_files_carry_no_cors_header_vd10(settings: Any, tmp_path: Any) -> None:
    """VD-10 (ZAP 10098): WhiteNoise must not add ``Access-Control-Allow-Origin: *``.

    Built through WhiteNoise's own middleware on a temporary static root, so no collectstatic
    is needed. The setting is read from the project settings.
    """
    from django.test import RequestFactory
    from whitenoise.middleware import WhiteNoiseMiddleware

    (tmp_path / "css").mkdir()
    (tmp_path / "css" / "app.css").write_text("body{}\n")
    settings.STATIC_ROOT = str(tmp_path)
    assert settings.WHITENOISE_ALLOW_ALL_ORIGINS is False
    middleware = WhiteNoiseMiddleware(lambda request: HttpResponse("app", status=404))
    request = RequestFactory().get("/static/css/app.css", HTTP_ORIGIN="https://other.example")
    response = middleware(request)
    assert response.status_code == 200
    assert not response.has_header("Access-Control-Allow-Origin")
