"""URL configuration of the phase 5 security tests: the real routes plus four test routes.

``test/undeclared`` has no ``@policy`` declaration (TC-073), ``test/boom`` raises an exception
whose text must never reach the user (TC-090), ``test/slow`` holds a request open at a gate so a
second request can run meanwhile (TC-342) and ``test/conflict`` raises a ``ConflictError`` (TC-182).
"""

from __future__ import annotations

import threading

from django.http import HttpRequest, HttpResponse
from django.urls import path

from policy.decorators import policy
from tracker.urls import handler400, handler403, handler404, handler500  # noqa: F401
from tracker.urls import urlpatterns as real_patterns
from urls_accounts import conflict_view

POISON = "SECRET_KEY /srv/app/settings.py SELECT * FROM user_account"
GATE = {"entered": threading.Event(), "release": threading.Event()}


def undeclared_view(request: HttpRequest) -> HttpResponse:
    return HttpResponse("secret")


@policy("view_items")
def boom_view(request: HttpRequest) -> HttpResponse:
    raise RuntimeError(POISON)


@policy("view_items")
def slow_view(request: HttpRequest) -> HttpResponse:
    request.session["slow"] = "1"  # the session is saved at the end of the request
    GATE["entered"].set()
    GATE["release"].wait(timeout=30)
    return HttpResponse("slow done")


urlpatterns = [
    *real_patterns,
    path("test/undeclared", undeclared_view, name="test_undeclared"),
    path("test/boom", boom_view, name="test_boom"),
    path("test/slow", slow_view, name="test_slow"),
    path("test/conflict/<str:code>", conflict_view, name="test_conflict"),
]
