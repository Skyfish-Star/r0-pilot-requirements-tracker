"""The 413 guard for an upload POST that has no Content-Length (VD-27, D-30, ST-008, TC-135).

The proxy sets a Content-Length on every upload body it buffered completely. A chunked body over
its 10.5 MB buffer is streamed to the app without one (Caddy 2.11.9), and Django would read no body
and let the CSRF check answer 403. ``ChunkedUploadGuardMiddleware`` answers 413 with
``msg.upload_size`` before that check and without reading the body. Since VD-28 the proxy
answers 411 to such a request first, and this guard is defence in depth. These tests need no
database; the test through the test client, with the CSRF check on, is in
``test_security_uploads.py``.
"""

from __future__ import annotations

import html
import re
from typing import Any
from unittest.mock import Mock

import pytest
from django.http import HttpResponse
from django.test import RequestFactory

from tracker.messages import TEXT
from tracker.middleware import ChunkedUploadGuardMiddleware

SIZE = html.unescape(TEXT["msg.upload_size"])
PATH = "/items/5/attachments"


class UnreadableBody:
    """A ``wsgi.input`` that fails the test if anything reads it."""

    def read(self, *args: Any) -> bytes:
        raise AssertionError("the guard read the request body")

    readline = readlines = __iter__ = read


def guard() -> tuple[ChunkedUploadGuardMiddleware, Mock]:
    get_response = Mock(return_value=HttpResponse("passed on"))
    return ChunkedUploadGuardMiddleware(get_response), get_response


def post(path: str = PATH, method: str = "POST", **extra: Any) -> Any:
    request = RequestFactory().generic(method, path, secure=True, **extra)
    request.META["wsgi.input"] = UnreadableBody()
    return request


@pytest.mark.tc("TC-135")
@pytest.mark.parametrize("extra", [{}, {"CONTENT_LENGTH": ""}, {"CONTENT_LENGTH": "  "}])
def test_an_upload_post_without_a_content_length_is_413_and_never_reaches_the_app(
    extra: dict[str, str],
) -> None:
    middleware, get_response = guard()
    request = post(**extra)
    assert not request.META.get("CONTENT_LENGTH", "").strip()
    response = middleware(request)
    assert response.status_code == 413
    text = html.unescape(response.content.decode())
    assert SIZE in text
    assert re.search(r"Error ID: (<code>)?[0-9a-f]{12}\b", text), text
    assert response["Cache-Control"] == "no-store"
    get_response.assert_not_called()


@pytest.mark.tc("TC-135")
def test_an_htmx_upload_post_without_a_content_length_gets_the_notice_fragment() -> None:
    middleware, get_response = guard()
    response = middleware(post(HTTP_HX_REQUEST="true"))
    assert response.status_code == 413
    assert response["X-Error-Fragment"] == "1"
    text = html.unescape(response.content.decode())
    assert SIZE in text and 'id="notice-area"' in text and "<html" not in text
    assert response["Cache-Control"] == "no-store"
    get_response.assert_not_called()


@pytest.mark.tc("TC-135")
@pytest.mark.parametrize(
    ("method", "path", "extra"),
    [
        ("POST", PATH, {"CONTENT_LENGTH": "0"}),
        ("POST", PATH, {"CONTENT_LENGTH": "123"}),
        ("GET", PATH, {}),
        ("POST", "/items/5/attachments/", {}),
        ("POST", "/items/x/attachments", {}),
        ("POST", "/items/5/attachments/7", {}),
        ("POST", "/items/5/other", {}),
    ],
)
def test_everything_else_passes_through_untouched(
    method: str, path: str, extra: dict[str, str]
) -> None:
    middleware, get_response = guard()
    request = post(path, method, **extra)
    response = middleware(request)
    assert response.status_code == 200 and response.content == b"passed on"
    get_response.assert_called_once_with(request)


@pytest.mark.tc("TC-135")
def test_the_guard_stands_before_the_csrf_check(settings: Any) -> None:
    order = list(settings.MIDDLEWARE)
    guard_at = order.index("tracker.middleware.ChunkedUploadGuardMiddleware")
    assert guard_at < order.index("django.middleware.csrf.CsrfViewMiddleware")
