"""Outermost WSGI wrapper that answers ``/healthz`` (API-001, MOD-001).

It runs before the host check, the SSL redirect and the restore gate, so the container health
check works while the app is closed to users. It reads nothing from the request and touches no
database.
"""

from __future__ import annotations

from collections.abc import Iterable
from wsgiref.types import StartResponse, WSGIApplication, WSGIEnvironment


class HealthzMiddleware:
    """Answer GET and HEAD ``/healthz`` with 200 ``ok``; pass everything else on."""

    def __init__(self, app: WSGIApplication) -> None:
        self.app = app

    def __call__(self, environ: WSGIEnvironment, start_response: StartResponse) -> Iterable[bytes]:
        method = environ.get("REQUEST_METHOD", "")
        if environ.get("PATH_INFO") == "/healthz" and method in ("GET", "HEAD"):
            body = b"ok"
            start_response(
                "200 OK",
                [
                    ("Content-Type", "text/plain; charset=utf-8"),
                    ("Content-Length", str(len(body))),
                    ("Cache-Control", "no-store"),
                    ("X-Content-Type-Options", "nosniff"),
                ],
            )
            return [] if method == "HEAD" else [body]
        return self.app(environ, start_response)
