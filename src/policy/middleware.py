"""Deny-by-default middleware and the route enumeration helper (MOD-002, SEC-023).

A resolved view without a ``@policy`` declaration is refused with 403, even for an Admin. The
only views that may go without are the public ones named here: the login pages, logout, static
files and the health check. The forced-state screens (password change, enrolment) are declared
views (``change_own_password``, ``enrol_mfa``) and need no exemption.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from typing import Any, Final

from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.urls import URLPattern, URLResolver

logger = logging.getLogger("tracker.policy")

PUBLIC_VIEW_NAMES: Final = frozenset({"login", "login_code", "logout", "static", "healthz"})


def is_declared(view: Callable[..., Any]) -> bool:
    return getattr(view, "policy_action", None) is not None


class DenyByDefaultMiddleware:
    """Refuse a routed view that has no policy declaration and is not public."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        return self.get_response(request)

    def process_view(
        self,
        request: HttpRequest,
        view_func: Callable[..., Any],
        view_args: tuple[Any, ...],
        view_kwargs: dict[str, Any],
    ) -> HttpResponse | None:
        if is_declared(view_func):
            return None
        match = getattr(request, "resolver_match", None)
        if match is not None and match.url_name in PUBLIC_VIEW_NAMES:
            return None
        logger.error("view without a policy declaration refused")
        raise PermissionDenied


def iter_views(
    patterns: list[URLPattern | URLResolver],
) -> Iterator[tuple[str | None, Callable[..., Any]]]:
    """Yield ``(url name, view)`` for every route of a URL configuration (SEC-023 test)."""
    for entry in patterns:
        if isinstance(entry, URLResolver):
            yield from iter_views(entry.url_patterns)
        else:
            yield entry.name, entry.callback
