"""Template filters of the item screens (MOD-006, NFR-012, REQ-044, REQ-056, REQ-059).

All of them return plain strings, so Django's auto-escaping applies; nothing is marked safe.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from django import template

from tracker.messages import TEXT, fill

register = template.Library()


@register.filter  # type: ignore[untyped-decorator]
def utc_text(value: datetime | None) -> str:
    """The visible UTC text of a stored time: ``yyyy-mm-dd hh:mm:ss`` (NFR-012)."""
    return "" if value is None else value.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")


@register.filter  # type: ignore[untyped-decorator]
def utc_iso(value: datetime | None) -> str:
    """The ``datetime`` attribute of a ``<time>`` element: UTC ISO 8601 (NFR-012)."""
    return "" if value is None else value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@register.filter  # type: ignore[untyped-decorator]
def assignee_label(assignee: Any) -> str:
    """ "No assignee", the name, or "{name} (disabled)" for a disabled or anonymised assignee.

    An anonymised account shows its placeholder name and is always disabled (REQ-044, REQ-059).
    """
    if assignee is None:
        return TEXT["msg.no_assignee"]
    if not assignee.is_enabled:
        return fill("msg.assignee_disabled", name=assignee.display_name)
    return str(assignee.display_name)
