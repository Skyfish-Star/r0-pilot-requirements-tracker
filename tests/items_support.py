"""Shared helpers of the INC-07 item tests: priority rows, an item factory, form posts.

Every value is generated. The four ``priority_level`` rows are seeded by ``items.0002``, but a
transactional test flushes the table, so ``ensure_levels`` puts them back (idempotent).
"""

from __future__ import annotations

import re
import secrets
from datetime import datetime
from typing import Any

from django.db.models import Max
from django.test import Client
from django.utils import timezone

from accounts.models import User
from items.models import Item, PriorityLevel

LEVEL_NAMES = {1: "Critical", 2: "High", 3: "Medium", 4: "Low"}
VERSION_FIELD = re.compile(r'name="version" value="([0-9]*)"')


def ensure_levels() -> None:
    for pk, name in LEVEL_NAMES.items():
        PriorityLevel.objects.get_or_create(pk=pk, defaults={"name": name})


def level_id(priority: str) -> int:
    return {name: pk for pk, name in LEVEL_NAMES.items()}[priority]


def make_item(
    reporter: User,
    *,
    title: str | None = None,
    type: str = "requirement",  # noqa: A002 - the column name
    priority: str = "Medium",
    status: str = "New",
    assignee: User | None = None,
    description: str = "A generated description.",
    bug_steps: str | None = None,
    bug_expected: str | None = None,
    bug_actual: str | None = None,
    created_at: datetime | None = None,
) -> Item:
    """Create an item at the last rank of its level (the rank service is not under test here)."""
    ensure_levels()
    pk = level_id(priority)
    top = Item.objects.filter(priority_id=pk).aggregate(top=Max("level_rank"))["top"] or 0
    moment = created_at or timezone.now()
    return Item.objects.create(
        type=type,
        title=title or f"Item {secrets.token_hex(4)}",
        description=description,
        bug_steps=bug_steps,
        bug_expected=bug_expected,
        bug_actual=bug_actual,
        priority_id=pk,
        status=status,
        level_rank=top + 1,
        reporter_id=reporter.pk,
        assignee_id=assignee.pk if assignee is not None else None,
        version=1,
        created_at=moment,
        updated_at=moment,
    )


def capture_data(**overrides: Any) -> dict[str, str]:
    """A valid capture form; a value of None removes the key (a field that is not sent)."""
    data: dict[str, Any] = {
        "title": f"Title {secrets.token_hex(4)}",
        "description": "A generated description.",
        "type": "requirement",
        "priority": "Medium",
    }
    data.update(overrides)
    return {name: value for name, value in data.items() if value is not None}


def capture(client: Client, **overrides: Any) -> Any:
    return client.post("/items/new", capture_data(**overrides))


def edit_data(item: Item, **overrides: Any) -> dict[str, Any]:
    """The edit form as the page shows it for the stored item, with the given changes."""
    data: dict[str, Any] = {
        "title": item.title,
        "description": item.description,
        "type": item.type,
        "bug_steps": item.bug_steps or "",
        "bug_expected": item.bug_expected or "",
        "bug_actual": item.bug_actual or "",
        "version": str(item.version),
    }
    data.update(overrides)
    return {name: value for name, value in data.items() if value is not None}


def edit(client: Client, item: Item, **overrides: Any) -> Any:
    return client.post(f"/items/{item.pk}/edit", edit_data(item, **overrides))


def hidden_version(body: str) -> str:
    match = VERSION_FIELD.search(body)
    assert match is not None, "the edit form has no hidden version"
    return match.group(1)


def titles_in_order(body: str, titles: list[str]) -> list[str]:
    """The given titles sorted by where they first appear in the page."""
    return sorted(titles, key=body.index)


def snapshot(item: Item) -> dict[str, Any]:
    """Every column of the item row, for "unchanged" comparisons."""
    fresh = Item.objects.get(pk=item.pk)
    return {field.attname: getattr(fresh, field.attname) for field in Item._meta.concrete_fields}
