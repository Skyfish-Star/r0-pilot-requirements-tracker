"""Item list, capture, view and edit (API-009 to API-012; MOD-006).

Every view declares one ``@policy`` action and never tests a role itself. Check order (software
design, "Status order and silent cases"): authentication (302 or 401), object lookup (404, in the
loader), policy (403), input validation (400, or 200 with the form re-rendered), then the version
check (API-012: 200 with the current values). The write of a form is one savepoint with its audit
entry; a database error rolls both back and the form is shown again with ``msg.save_failed`` and
an error ID, so no partial change is stored (REQ-058).
"""

from __future__ import annotations

import logging
import re
from itertools import groupby
from operator import attrgetter
from typing import Any, Final

from django.core.exceptions import PermissionDenied
from django.db import DatabaseError
from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseNotAllowed,
    HttpResponseRedirect,
)
from django.shortcuts import render

from items import service
from items.forms import ALL_FIELDS, LABELS, LIMITS, ItemForm
from items.models import Item
from policy.decorators import policy
from policy.rules import STATUSES, can, editable_fields
from tracker.errors import (
    DENIAL_ATTRIBUTE,
    MESSAGES,
    conflict_messages,
    is_htmx,
    new_error_id,
    render_error,
)
from tracker.messages import TEXT, fill

logger = logging.getLogger("tracker.items")

_VERSION_SHAPE: Final = re.compile(r"[0-9]{1,10}")
_BUG_FIELDS: Final = service.BUG_FIELDS
_LONG_TEXT: Final = frozenset({"description", *service.BUG_FIELDS})
_PRIORITY_CHOICES: Final = tuple(service.PRIORITY_IDS)
_CAPTURE_ORDER: Final = ("title", "description", "type", "priority", *service.BUG_FIELDS)
_EDIT_ORDER: Final = ("title", "description", "type", *service.BUG_FIELDS)


class BadFilter(Exception):  # noqa: N818 - a signal, not an error type
    """A ``status`` or ``type`` query value outside its allowlist (API-009, SEC-031)."""


def item_loader(**kwargs: Any) -> tuple[Item, None]:
    """Resolve the item of the URL; an unknown ID is a 404 before ``can()`` runs."""
    item = (
        Item.objects.select_related("priority", "reporter", "assignee")
        .filter(pk=kwargs["item_id"])
        .first()
    )
    if item is None:
        raise Http404
    return item, None


def _wrong_method(request: HttpRequest, allowed: list[str]) -> HttpResponse | None:
    return None if request.method in allowed else HttpResponseNotAllowed(allowed)


# --- API-009: the list ------------------------------------------------------------------------


def _filter_value(request: HttpRequest, name: str, allowed: tuple[str, ...]) -> str | None:
    """One optional allowlisted query value; an empty value means "All"."""
    values = request.GET.getlist(name)
    if not values:
        return None
    if len(values) != 1:
        raise BadFilter
    value: str = values[0]
    if value == "":
        return None
    if value not in allowed:
        raise BadFilter
    return value


@policy("view_items")
def item_list(request: HttpRequest) -> HttpResponse:
    """API-009: items ordered by priority then rank, one query, filters by status and type."""
    if (refused := _wrong_method(request, ["GET"])) is not None:
        return refused
    try:
        status = _filter_value(request, "status", STATUSES)
        item_type = _filter_value(request, "type", service.TYPES)
    except BadFilter:
        return render_error(request, 400, MESSAGES["msg.err_400"])

    queryset = (
        Item.objects.select_related("priority", "assignee")
        .defer("description", "bug_steps", "bug_expected", "bug_actual")
        .order_by("priority_id", "level_rank")
    )
    if status is not None:
        queryset = queryset.filter(status=status)
    if item_type is not None:
        queryset = queryset.filter(type=item_type)
    items = list(queryset)
    filtered = status is not None or item_type is not None

    levels = [
        {"name": rows[0].priority.name, "items": rows}
        for _, group in groupby(items, key=attrgetter("priority_id"))
        for rows in [list(group)]
    ]
    user = request.user
    # The Move column is hidden while a filter is active: the user never ranks inside a partial
    # view (SD-07). The controls themselves come with INC-09.
    show_move = not filtered and any(can(user, "set_rank", item) for item in items)
    context = {
        "levels": levels,
        "has_items": bool(items),
        "filtered": filtered,
        "status": status or "",
        "type": item_type or "",
        "statuses": STATUSES,
        "types": service.TYPES,
        "show_move": show_move,
        "empty_text": TEXT["msg.filter_empty"] if filtered else TEXT["msg.list_empty"],
    }
    template = "items/_list.html" if is_htmx(request) else "items/list.html"
    return render(request, template, context)


# --- the form shared by capture and edit ------------------------------------------------------


def _error_texts(form: ItemForm) -> tuple[dict[str, str], set[str], list[dict[str, str]]]:
    """The field messages, the fields marked invalid, and the summary entries of a refused form."""
    texts: dict[str, str] = {}
    invalid: set[str] = set()
    summary: list[dict[str, str]] = []
    for name, code in form.error_codes().items():
        invalid.add(name)
        if code == "bug_only":
            continue
        if code == "max_length":
            texts[name] = fill("msg.field_too_long", field=LABELS[name], n=LIMITS[name])
        else:  # required, or a choice that is not one of the offered values
            texts[name] = fill("msg.field_required", field=LABELS[name])
    for name in _CAPTURE_ORDER:
        if name in texts:
            summary.append({"anchor": f"id_{name}", "text": texts[name]})
    if form.bug_only_fields:
        labels = ", ".join(LABELS[name] for name in form.bug_only_fields)
        summary.append(
            {"anchor": f"id_{form.bug_only_fields[0]}", "text": fill("msg.bug_only", fields=labels)}
        )
    return texts, invalid, summary


def _same(submitted: str, stored: str | None) -> bool:
    """Compare typed text with the stored value the way the form would clean it."""
    typed = submitted.replace(chr(13) + chr(10), chr(10)).replace(chr(13), chr(10)).strip()
    return typed == (stored or "")


def _form_page(
    request: HttpRequest,
    *,
    mode: str,
    values: dict[str, str],
    item: Item | None = None,
    version: str = "",
    allowed: frozenset[str] = frozenset(ALL_FIELDS),
    texts: dict[str, str] | None = None,
    invalid: set[str] | None = None,
    summary: list[dict[str, str]] | None = None,
    stale_item: Item | None = None,
    error_id: str | None = None,
    status: int = 200,
) -> HttpResponse:
    """Render SCR-007 (capture) or SCR-009 (edit) with the input kept."""
    order = _CAPTURE_ORDER if mode == "capture" else _EDIT_ORDER
    fields: dict[str, dict[str, Any]] = {}
    for name in order:
        entry: dict[str, Any] = {
            "name": name,
            "label": LABELS[name],
            "value": values.get(name, ""),
            "limit": LIMITS.get(name),
            "error": (texts or {}).get(name, ""),
            "invalid": name in (invalid or set()),
            "editable": name in allowed,
            "long": name in _LONG_TEXT,
            "current": None,
        }
        if stale_item is not None and name != "priority":
            stored = getattr(stale_item, name)
            if not _same(values.get(name, ""), stored):
                entry["current"] = stored or ""
        fields[name] = entry
    banner, banner_kind = "", ""
    if stale_item is not None:
        banner, banner_kind = conflict_messages["stale"], "stale"
    elif error_id is not None:
        banner, banner_kind = fill("msg.save_failed", id=error_id), "failed"
    context = {
        "mode": mode,
        "item": item,
        "action": "/items/new" if item is None else f"/items/{item.pk}/edit",
        "cancel_url": "/items/" if item is None else f"/items/{item.pk}/",
        "version": version,
        "fields": fields,
        "priorities": _PRIORITY_CHOICES,
        "types": service.TYPES,
        "summary": summary or [],
        "banner": banner,
        "banner_kind": banner_kind,
    }
    response = render(request, "items/form.html", context, status=status)
    response["Cache-Control"] = "no-store"
    return response


def _submitted(request: HttpRequest, names: Any) -> dict[str, str]:
    """The posted text of each field, kept as typed so the form can show it again."""
    return {name: request.POST.get(name, "") for name in names}


def _save_failed(error: Exception) -> str:
    """Log a failed save (type and error ID only, never content) and return the error ID."""
    error_id = new_error_id()
    logger.error(
        "item save failed", extra={"error_id": error_id, "error_type": type(error).__name__}
    )
    return error_id


# --- API-010: capture -------------------------------------------------------------------------


@policy("capture")
def item_capture(request: HttpRequest) -> HttpResponse:
    """API-010: GET the empty form (nothing preselected); POST creates a New item, last in level."""
    if (refused := _wrong_method(request, ["GET", "POST"])) is not None:
        return refused
    if request.method == "GET":
        return _form_page(request, mode="capture", values={})

    values = _submitted(request, _CAPTURE_ORDER)
    form = ItemForm(request.POST)
    if not form.is_valid():
        texts, invalid, summary = _error_texts(form)
        return _form_page(
            request, mode="capture", values=values, texts=texts, invalid=invalid, summary=summary
        )
    try:
        item = service.capture(request.user, form.cleaned_data)
    except DatabaseError as error:
        return _form_page(
            request, mode="capture", values=values, error_id=_save_failed(error), status=500
        )
    return HttpResponseRedirect(f"/items/{item.pk}/?notice=item_created")


# --- API-011: the item page -------------------------------------------------------------------


@policy("view_items", loader=item_loader)
def item_view(request: HttpRequest, item_id: int) -> HttpResponse:
    """API-011: every field of the item, dates also as visible UTC text."""
    if (refused := _wrong_method(request, ["GET"])) is not None:
        return refused
    item: Item = request.policy_item
    user = request.user
    can_edit = can(user, "edit_fields", item)
    has_panel = can_edit or any(
        can(user, action, item) for action in ("set_priority", "set_assignee", "move_status")
    )
    context = {
        "item": item,
        "can_edit": can_edit,
        "read_only": not has_panel,
        "read_only_text": TEXT["msg.read_only"],
        "no_attachments_text": TEXT["msg.no_attachments"],
        "bug_details": [
            ("Steps to reproduce", item.bug_steps),
            ("Expected behaviour", item.bug_expected),
            ("Actual behaviour", item.bug_actual),
        ],
    }
    return render(request, "items/view.html", context)


# --- API-012: edit ----------------------------------------------------------------------------


def _parse_version(value: object) -> int | None:
    if isinstance(value, str) and _VERSION_SHAPE.fullmatch(value):
        number = int(value)
        return number if number <= 4_294_967_295 else None
    return None


def _stored_values(item: Item, names: Any) -> dict[str, str]:
    return {name: getattr(item, name) or "" for name in names}


@policy("edit_fields", loader=item_loader)
def item_edit(request: HttpRequest, item_id: int) -> HttpResponse:
    """API-012: edit the fields the role may change, with the version check."""
    if (refused := _wrong_method(request, ["GET", "POST"])) is not None:
        return refused
    item: Item = request.policy_item
    allowed = editable_fields(request.user, item)
    if request.method == "GET":
        return _form_page(
            request,
            mode="edit",
            item=item,
            version=str(item.version),
            allowed=allowed,
            values=_stored_values(item, _EDIT_ORDER),
        )

    version = _parse_version(request.POST.get("version"))
    if version is None:
        return render_error(request, 400, MESSAGES["msg.err_400"])
    # Fields the role may not edit show the stored value; the others show what was typed.
    values = _stored_values(item, _EDIT_ORDER)
    values.update(_submitted(request, [name for name in _EDIT_ORDER if name in allowed]))
    form = ItemForm(request.POST, allowed=allowed, item_type=item.type)
    if not form.is_valid():
        texts, invalid, summary = _error_texts(form)
        return _form_page(
            request,
            mode="edit",
            item=item,
            version=str(version),
            allowed=allowed,
            values=values,
            texts=texts,
            invalid=invalid,
            summary=summary,
        )
    try:
        service.change(request.user, item.pk, version, form.cleaned_data)
    except service.StaleVersion as stale:
        # 200, not 409 (UC-012): the submitted values stay, the current ones are shown beside the
        # form and the hidden version is the current one, so the next submit compares against it.
        return _form_page(
            request,
            mode="edit",
            item=item,
            version=str(stale.current.version),
            allowed=allowed,
            values=values,
            stale_item=stale.current,
        )
    except service.RightsLost:
        setattr(request, DENIAL_ATTRIBUTE, ("item", int(item.pk)))
        raise PermissionDenied from None
    except DatabaseError as error:
        return _form_page(
            request,
            mode="edit",
            item=item,
            version=str(version),
            allowed=allowed,
            values=values,
            error_id=_save_failed(error),
            status=500,
        )
    return HttpResponseRedirect(f"/items/{item.pk}/?notice=item_saved")
