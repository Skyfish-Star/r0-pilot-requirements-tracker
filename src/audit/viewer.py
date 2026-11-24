"""Query parsing and row text of the audit viewer (API-031, MOD-009, SEC-031, SEC-047, SEC-049).

No Django request or database code here, so the rules are tested without a database. Every query
value comes from an allowlist or a fixed pattern; anything else is refused (``BadQuery``, a 400).
Dates are read as UTC calendar dates: ``from`` starts at 00:00:00 UTC of that day, ``to`` includes
the whole of its day.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final
from urllib.parse import urlencode

from audit.codes import ACTION_CODES

PAGE_SIZE: Final = 50
# Dates before the year 2000 hold no entry (the product is newer) and MariaDB's DATETIME cannot
# hold every year, so the viewer refuses them instead of passing them on.
FIRST_YEAR: Final = 2000
LAST_YEAR: Final = 9998

_DATE_SHAPE: Final = re.compile(r"\A[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
_PAGE_SHAPE: Final = re.compile(r"\A[0-9]{1,6}\Z")


class BadQuery(Exception):  # noqa: N818 - a signal, not an error type
    """A query value outside its allowlist or pattern (a 400)."""


@dataclass(frozen=True)
class Filters:
    start: date | None
    end: date | None
    action: str | None
    page: int

    def lower_bound(self) -> datetime | None:
        """First instant to list (inclusive): 00:00:00 UTC of ``from``."""
        return (
            None if self.start is None else datetime.combine(self.start, datetime.min.time(), UTC)
        )

    def upper_bound(self) -> datetime | None:
        """First instant not to list (exclusive): 00:00:00 UTC of the day after ``to``."""
        if self.end is None:
            return None
        return datetime.combine(self.end + timedelta(days=1), datetime.min.time(), UTC)


def _single(values: Sequence[str]) -> str | None:
    """The one value of a parameter; an empty value means "not set"; a repeated one is refused."""
    if not values:
        return None
    if len(values) != 1:
        raise BadQuery
    return values[0] or None


def _day(value: str | None) -> date | None:
    if value is None:
        return None
    if not _DATE_SHAPE.fullmatch(value):
        raise BadQuery
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d").date()  # noqa: DTZ007 - a calendar date
    except ValueError:
        raise BadQuery from None
    if not FIRST_YEAR <= parsed.year <= LAST_YEAR:
        raise BadQuery
    return parsed


def parse_filters(query: Mapping[str, Sequence[str]]) -> Filters:
    """The filters of API-031 from ``QueryDict.lists()``-style data; ``BadQuery`` if any is bad."""
    start = _day(_single(query.get("from", ())))
    end = _day(_single(query.get("to", ())))
    action = _single(query.get("action", ()))
    if action is not None and action not in ACTION_CODES:
        raise BadQuery
    raw_page = _single(query.get("page", ()))
    if raw_page is None:
        page = 1
    else:
        if not _PAGE_SHAPE.fullmatch(raw_page):
            raise BadQuery
        page = int(raw_page)
        if page < 1:
            raise BadQuery
    return Filters(start=start, end=end, action=action, page=page)


def page_count(total: int) -> int:
    """Pages for ``total`` rows; an empty list still has page 1 (it shows the empty message)."""
    return max(1, -(-total // PAGE_SIZE))


def query_for(filters: Filters, page: int) -> str:
    """The query string of a page link, built only from the validated values."""
    pairs: list[tuple[str, str]] = []
    if filters.start is not None:
        pairs.append(("from", filters.start.isoformat()))
    if filters.end is not None:
        pairs.append(("to", filters.end.isoformat()))
    if filters.action is not None:
        pairs.append(("action", filters.action))
    if page != 1:
        pairs.append(("page", str(page)))
    return urlencode(pairs)


def actor_text(actor_type: str, actor_user_id: int | None, actor_address: Any) -> str:
    """The actor column: an internal ID, the fixed words, or the address of a failed login.

    A login name is never stored, so none can be shown (SEC-047). The address is the actor of a
    failed login or a throttle entry only (``ck_audit_address_only``).
    """
    if actor_type == "user":
        return f"User {actor_user_id}"
    if actor_type == "address":
        try:
            return f"Address {ipaddress.ip_address(bytes(actor_address))}"
        except (ValueError, TypeError):
            return "Address (unreadable)"
    return "Operator" if actor_type == "operator" else "System"


def target_text(target_type: str | None, target_id: int | None) -> str:
    """The target column: ``user 12``, ``item 5``, ``attachment 3``, or a dash."""
    if target_type is None or target_id is None:
        return "-"
    return f"{target_type} {target_id}"
