"""Security-header and conflict middleware (MOD-001, SEC-022, SEC-034, SEC-043, SEC-073)."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any

from django.http import HttpRequest, HttpResponse

from tracker.errors import ConflictError, handler409, render_error
from tracker.messages import TEXT

logger = logging.getLogger("tracker.attachments")

_UPLOAD_PATH = re.compile(r"/items/[0-9]+/attachments")

CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; object-src 'none'; "
    "base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
)

# Set only when the response does not carry the header already, so a view can give its own value
# (the attachment sandbox policy of API-019 is never overwritten).
_DEFAULT_HEADERS = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "DENY",
}


class SecurityHeadersMiddleware:
    """Outermost middleware: fixed headers on every response, no-store when signed in.

    Strict-Transport-Security comes from Django's ``SecurityMiddleware`` (``SECURE_HSTS_*``).
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        response = self.get_response(request)
        for name, value in _DEFAULT_HEADERS.items():
            response.headers.setdefault(name, value)
        user: Any = getattr(request, "user", None)
        if getattr(user, "is_authenticated", False):
            response.headers["Cache-Control"] = "no-store"
        return response


class ConflictMiddleware:
    """Render ``ConflictError`` as the 409 page or notice fragment (Django has no handler409).

    ``process_exception`` runs after ``ATOMIC_REQUESTS`` has rolled the view's transaction back,
    so nothing is saved. No audit entry is written for a 409.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        return self.get_response(request)

    def process_exception(self, request: HttpRequest, exception: Exception) -> HttpResponse | None:
        if isinstance(exception, ConflictError):
            return handler409(request, exception)
        return None


class ChunkedUploadGuardMiddleware:
    """413 for an upload POST that arrives without a Content-Length: defence in depth (VD-28).

    The proxy refuses such a POST with 411 before the app is contacted (Caddyfile, D-30, ST-008,
    TC-135), so this guard answers only if a request reaches the app by another route. Django
    reads no body without a Content-Length, so the CSRF check would otherwise refuse it with a
    misleading 403. This middleware stands in front of ``CsrfViewMiddleware`` and of everything
    that reads ``request.POST`` or the body; it never reads the body and stores nothing.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if (
            request.method == "POST"
            and _UPLOAD_PATH.fullmatch(request.path_info)
            and not request.META.get("CONTENT_LENGTH", "").strip()
        ):
            logger.warning("upload refused: body without a Content-Length")
            return render_error(request, 413, TEXT["msg.upload_size"])
        return self.get_response(request)
