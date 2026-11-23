"""URL configuration of the account tests: the real routes plus stand-ins for later increments.

The item list (``/`` and ``/items/``, INC-07) and the enrolment screen (``/account/mfa/enrol``,
INC-04) do not exist yet. The stand-ins are declared views (``@policy``) that render the base
template, so the account menu, the notice area and the policy check run as they will for the real
pages. When INC-07 exists the stand-ins are removed and the same tests run against the real list.
"""

from __future__ import annotations

from django.http import HttpRequest, HttpResponse
from django.template import engines
from django.urls import path

from policy.decorators import policy
from tracker.urls import handler400, handler403, handler404, handler500  # noqa: F401
from tracker.urls import urlpatterns as real_patterns

_PAGE = "{% extends 'base.html' %}{% block content %}<h1>{{ title }}</h1>{% endblock %}"


def _page(request: HttpRequest, title: str) -> HttpResponse:
    template = engines["django"].from_string(_PAGE)
    return HttpResponse(template.render({"title": title}, request))


@policy("view_items")
def item_list(request: HttpRequest) -> HttpResponse:
    return _page(request, "Items")


@policy("enrol_mfa")
def enrol_stub(request: HttpRequest) -> HttpResponse:
    return _page(request, "Authenticator enrolment")


urlpatterns = [
    *real_patterns,
    path("", item_list, name="home"),
    path("items/", item_list, name="item_list"),
    path("account/mfa/enrol", enrol_stub, name="enrol_mfa"),
]
