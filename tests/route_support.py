"""Route enumeration for the security tests: every routed URL of the project, IDs filled in.

The routes come from the active URL configuration, so a route added later is covered without a
change here. The test routes of ``urls_accounts`` and ``urls_security`` (names that start with
``test_``) are left out of the enumeration.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from django.urls import URLPattern, URLResolver, get_resolver

# The three URL names that need no session (DenyByDefaultMiddleware): the login page, the code
# step and logout. ``/static/`` and ``/healthz`` are not routed in the URL configuration.
PUBLIC_NAMES = frozenset({"login", "login_code", "logout"})
_PARAMETER = re.compile(r"<(?:\w+:)?(\w+)>")


def _walk(patterns: list[URLPattern | URLResolver], prefix: str) -> Iterator[tuple[str, str]]:
    for pattern in patterns:
        if isinstance(pattern, URLResolver):
            yield from _walk(pattern.url_patterns, prefix + str(pattern.pattern))
        else:
            yield pattern.name or "", "/" + prefix + str(pattern.pattern)


def routes() -> list[tuple[str, str]]:
    """``(url name, route text)`` of every project route, e.g. ``items/<int:item_id>/``."""
    found = list(_walk(get_resolver().url_patterns, ""))
    return [(name, route) for name, route in found if not name.startswith("test_")]


def concrete(route: str, values: dict[str, str]) -> str:
    """The route with each ``<converter:name>`` replaced by ``values[name]``."""
    return _PARAMETER.sub(lambda match: values[match.group(1)], route)


def routed_urls(values: dict[str, str]) -> list[tuple[str, str]]:
    """``(name, url)`` of every project route with the given values filled in."""
    return [(name, concrete(route, values)) for name, route in routes()]
