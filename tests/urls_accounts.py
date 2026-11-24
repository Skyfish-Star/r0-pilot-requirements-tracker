"""URL configuration of the account and Admin tests: the real routes plus one test route.

Since INC-07 the item list (``/`` and ``/items/``) is the real one; the stand-in views that INC-03
needed are gone. The extra route raises a ``ConflictError`` as a view of a later increment would
(TC-217). It is declared with ``@policy`` like every other view.
"""

from __future__ import annotations

from django.http import HttpRequest, HttpResponse
from django.urls import path

from policy.decorators import policy
from tracker.errors import ConflictError
from tracker.urls import handler400, handler403, handler404, handler500  # noqa: F401
from tracker.urls import urlpatterns as real_patterns


@policy("view_items")
def conflict_view(request: HttpRequest, code: str) -> HttpResponse:
    """Raise ``ConflictError(code)`` as a view of a later increment would (TC-217)."""
    raise ConflictError(code)


urlpatterns = [
    *real_patterns,
    path("test/conflict/<str:code>", conflict_view, name="test_conflict"),
]
