"""Item list, capture, view and edit (API-009 to API-015; MOD-006).

Every view declares one ``@policy`` action and never tests a role itself. Check order (software
design, "Status order and silent cases"): authentication (302 or 401), object lookup (404, in the
loader), policy (403), input validation (400, or 200 with the form re-rendered), then the version
check (API-012: 200 with the current values). The write of a form is one savepoint with its audit
entry; a database error rolls both back and the form is shown again with ``msg.save_failed`` and
an error ID, so no partial change is stored (REQ-058).

The three action endpoints (API-013 to API-015) check in the same order: policy (403), then the
values (400), then the version of the locked row (409 through ``ConflictError``). A valid ``to``
that the transition table refuses is a 403 (``msg.transition_refused``), never a 400. They answer
an HTMX request with the whole action area (and the facts list out of band) carrying the new
version, and a normal request with a 302.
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

from accounts.models import User
from attachments.panel import panel_context
from audit.writer import record_after_refusal
from items import rank, service
from items.forms import (
    ALL_FIELDS,
    LABELS,
    LIMITS,
    AssigneeForm,
    ItemForm,
    MoveForm,
    PriorityForm,
    RankForm,
    StatusForm,
)
from items.models import Item
from policy.decorators import policy
from policy.rules import STATUSES, allowed_transition, can, editable_fields
from tracker.errors import (
    DENIAL_ATTRIBUTE,
    MESSAGES,
    ConflictError,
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
        {"name": rows[0].priority.name, "priority_id": rows[0].priority_id, "items": rows}
        for _, group in groupby(items, key=attrgetter("priority_id"))
        for rows in [list(group)]
    ]
    user = request.user
    # The Move column is hidden while a filter is active: the user never ranks inside a partial
    # view (SD-07).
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


# --- the action area shared by API-011 and API-013 to API-015 -----------------------------------


def _action_context(user: Any, item: Item, action_text: str = "") -> dict[str, Any]:
    """What the action area shows the user for the item as it is now (SCR-008, UC-014 to UC-018).

    The buttons are exactly the transitions ``allowed_transition`` gives this user; the priority
    and assignee panels are for the roles that ``can()`` allows. The assignee picker lists enabled
    users only (display names and ids) and is built for those roles only (UX issue 3d).
    """
    can_edit = can(user, "edit_fields", item)
    moves = [to for to in STATUSES if allowed_transition(user, item, to)]
    can_priority = can(user, "set_priority", item)
    can_assignee = can(user, "set_assignee", item)
    assignees: list[dict[str, Any]] = []
    if can_assignee:
        assignees = [
            {"id": pk, "name": name}
            for pk, name in User.objects.filter(is_enabled=True)
            .order_by("display_name", "pk")
            .values_list("pk", "display_name")
        ]
    return {
        "item": item,
        "can_edit": can_edit,
        "status_moves": moves,
        "can_set_priority": can_priority,
        "can_set_assignee": can_assignee,
        "priorities": _PRIORITY_CHOICES,
        "assignees": assignees,
        "no_assignee_text": TEXT["msg.no_assignee"],
        "read_only": not (can_edit or can_priority or can_assignee or moves),
        "read_only_text": TEXT["msg.read_only"],
        "no_attachments_text": TEXT["msg.no_attachments"],
        "action_text": action_text,
    }


# --- API-011: the item page -------------------------------------------------------------------


@policy("view_items", loader=item_loader)
def item_view(request: HttpRequest, item_id: int) -> HttpResponse:
    """API-011: every field of the item, dates also as visible UTC text."""
    if (refused := _wrong_method(request, ["GET"])) is not None:
        return refused
    item: Item = request.policy_item
    context = _action_context(request.user, item)
    context.update(panel_context(request.user, item))  # the attachments panel (SCR-010)
    context["bug_details"] = [
        ("Steps to reproduce", item.bug_steps),
        ("Expected behaviour", item.bug_expected),
        ("Actual behaviour", item.bug_actual),
    ]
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


# --- API-013 to API-015: status, priority, assignee ---------------------------------------------


def _fresh_item(item_id: int) -> Item:
    item: Item = (
        Item.objects.select_related("priority", "reporter", "assignee").filter(pk=item_id).get()
    )
    return item


def _answer(request: HttpRequest, item_id: int, notice: str, action_text: str) -> HttpResponse:
    """302 to the item page, or the whole action area with the new version for HTMX."""
    if not is_htmx(request):
        suffix = f"?notice={notice}" if notice else ""
        return HttpResponseRedirect(f"/items/{item_id}/{suffix}")
    item = _fresh_item(item_id)
    context = _action_context(request.user, item, action_text)
    context.update({"notice_text": None, "error_text": None})  # the notice area is cleared
    response = render(request, "items/_actions_response.html", context)
    response["Cache-Control"] = "no-store"
    return response


def _lost_right(request: HttpRequest, item: Item) -> PermissionDenied:
    setattr(request, DENIAL_ATTRIBUTE, ("item", int(item.pk)))
    return PermissionDenied()


def _transition_refused(request: HttpRequest, item: Item) -> HttpResponse:
    """403 with ``msg.transition_refused``; the authenticated refusal is audited (RI-05)."""
    record_after_refusal("access_denied", request.user, ("item", int(item.pk)))
    return render_error(request, 403, TEXT["msg.transition_refused"])


@policy("move_status", loader=item_loader)
def item_status(request: HttpRequest, item_id: int) -> HttpResponse:
    """API-013: one status move, checked against the transition table (REQ-019 to REQ-025)."""
    if (refused := _wrong_method(request, ["POST"])) is not None:
        return refused
    item: Item = request.policy_item
    form = StatusForm(request.POST)
    form.is_valid()
    if "to" in form.errors:
        return render_error(request, 400, MESSAGES["msg.err_400"])
    to = request.POST["to"]
    if "version" in form.errors:
        return render_error(request, 400, MESSAGES["msg.err_400"])
    try:
        service.change_status(request.user, item.pk, form.cleaned_data["version"], to)
    except service.StaleVersion:
        raise ConflictError("stale") from None
    except service.RightsLost:
        return _transition_refused(request, item)
    saved = _fresh_item(item.pk)
    return _answer(
        request, item.pk, "status_changed", fill("msg.status_changed_to", status=saved.status)
    )


@policy("set_priority", loader=item_loader)
def item_priority(request: HttpRequest, item_id: int) -> HttpResponse:
    """API-014: the item goes last in the new level; both levels stay 1 to n (REQ-014, REQ-015)."""
    if (refused := _wrong_method(request, ["POST"])) is not None:
        return refused
    item: Item = request.policy_item
    form = PriorityForm(request.POST)
    if not form.is_valid():
        return render_error(request, 400, MESSAGES["msg.err_400"])
    try:
        service.change_priority(
            request.user, item.pk, form.cleaned_data["version"], form.cleaned_data["priority"]
        )
    except service.StaleVersion:
        raise ConflictError("stale") from None
    except service.RightsLost:
        raise _lost_right(request, item) from None
    saved = _fresh_item(item.pk)
    size = Item.objects.filter(priority_id=saved.priority_id).count()
    position = fill("msg.rank_moved", n=saved.level_rank, m=size, priority=saved.priority.name)
    return _answer(request, item.pk, "", position)


@policy("set_assignee", loader=item_loader)
def item_assignee(request: HttpRequest, item_id: int) -> HttpResponse:
    """API-015: set an enabled user or clear the assignee (REQ-017, REQ-018)."""
    if (refused := _wrong_method(request, ["POST"])) is not None:
        return refused
    item: Item = request.policy_item
    form = AssigneeForm(request.POST)
    form.is_valid()
    if "version" in form.errors:
        return render_error(request, 400, MESSAGES["msg.err_400"])
    invalid = render_error(request, 400, TEXT["msg.assignee_invalid"])
    if "assignee" in form.errors:
        return invalid
    assignee_id: int | None = form.cleaned_data["assignee_id"]
    if (
        assignee_id is not None
        and not User.objects.filter(pk=assignee_id, is_enabled=True).exists()
    ):
        return invalid
    try:
        service.change_assignee(request.user, item.pk, form.cleaned_data["version"], assignee_id)
    except service.StaleVersion:
        raise ConflictError("stale") from None
    except service.RightsLost:
        raise _lost_right(request, item) from None
    except service.InvalidAssignee:
        return invalid
    return _answer(request, item.pk, "", "")


# --- API-016 and API-017: rank (drag, Up and Down) ----------------------------------------------


def _rank_400(request: HttpRequest) -> HttpResponse:
    """400 for an invalid ``position``, ``direction`` or ``version``; nothing is changed.

    An HTMX request shows ``msg.rank_failed`` in the notice area (TC-264); a normal request gets
    the generic page with ``msg.err_400`` (TC-312, TC-313).
    """
    text = TEXT["msg.rank_failed"] if is_htmx(request) else MESSAGES["msg.err_400"]
    return render_error(request, 400, text)


def _rank_answer(
    request: HttpRequest, item_id: int, result: rank.MoveResult, edge: str
) -> HttpResponse:
    """302 to the list, or the item's level table body for HTMX (rows with the new versions).

    The body starts with the status text: ``msg.rank_moved`` with the position the server saved,
    or ``msg.rank_edge`` when a step found the item already at the top or bottom (``edge``).
    """
    if not is_htmx(request):
        return HttpResponseRedirect("/items/")
    saved = _fresh_item(item_id)
    name = saved.priority.name
    if result.changed or not edge:
        text = fill("msg.rank_moved", n=result.position, m=result.size, priority=name)
    else:
        text = fill("msg.rank_edge", edge=edge, priority=name)
    rows = list(
        Item.objects.select_related("priority", "assignee")
        .defer("description", "bug_steps", "bug_expected", "bug_actual")
        .filter(priority_id=saved.priority_id)
        .order_by("level_rank")
    )
    context = {
        "level": {"name": name, "priority_id": saved.priority_id, "items": rows},
        "show_move": True,
        "move_text": text,
        "notice_text": None,
        "error_text": None,
    }
    response = render(request, "items/_level.html", context)
    response["Cache-Control"] = "no-store"
    return response


@policy("set_rank", loader=item_loader)
def item_rank(request: HttpRequest, item_id: int) -> HttpResponse:
    """API-016: put the item at ``position`` within its whole level (REQ-016, REQ-062).

    The level is read from the item. ``position`` is checked against the size of the level (400)
    before the version (409); the service checks the size again under the lock.
    """
    if (refused := _wrong_method(request, ["POST"])) is not None:
        return refused
    item: Item = request.policy_item
    form = RankForm(request.POST)
    if not form.is_valid():
        return _rank_400(request)
    position: int = form.cleaned_data["position"]
    if not 1 <= position <= Item.objects.filter(priority_id=item.priority_id).count():
        return _rank_400(request)
    try:
        result = service.change_rank(request.user, item.pk, form.cleaned_data["version"], position)
    except service.StaleVersion:
        raise ConflictError("stale") from None
    except service.RightsLost:
        raise _lost_right(request, item) from None
    except rank.PositionOutOfRange:
        return _rank_400(request)
    return _rank_answer(request, item.pk, result, "")


@policy("set_rank", loader=item_loader)
def item_move(request: HttpRequest, item_id: int) -> HttpResponse:
    """API-017: one place up or down within the whole level (REQ-061, REQ-062).

    At the top or bottom nothing changes and the answer says so (``msg.rank_edge``).
    """
    if (refused := _wrong_method(request, ["POST"])) is not None:
        return refused
    item: Item = request.policy_item
    form = MoveForm(request.POST)
    if not form.is_valid():
        return _rank_400(request)
    up = form.cleaned_data["direction"] == "up"
    try:
        result = service.step_rank(
            request.user, item.pk, form.cleaned_data["version"], -1 if up else 1
        )
    except service.StaleVersion:
        raise ConflictError("stale") from None
    except service.RightsLost:
        raise _lost_right(request, item) from None
    return _rank_answer(request, item.pk, result, "top" if up else "bottom")
