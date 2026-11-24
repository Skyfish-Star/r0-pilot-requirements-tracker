"""The Admin audit viewer (API-031, MOD-009, REQ-046, REQ-067, SEC-027, SEC-049).

Read only: the view declares ``@policy("read_audit")`` (Admin only) and runs one count and one
page query on ``tracker_audit.audit_log``. Newest first, 50 rows a page, filtered by an optional
UTC date range and an action code from the fixed list. There is no free-text search. Every value
is escaped by the template; nothing is marked safe. A bad value, or a page past the last one, is a
400 with the generic message and lists nothing.
"""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest, HttpResponse, HttpResponseNotAllowed
from django.shortcuts import render

from audit import viewer
from audit.codes import ACTION_CODES
from audit.models import AuditLog
from policy.decorators import policy
from tracker.errors import MESSAGES, render_error
from tracker.messages import TEXT

PATH = "/manage/audit"


def _row(entry: AuditLog) -> dict[str, Any]:
    return {
        "time": entry.occurred_at,
        "actor": viewer.actor_text(entry.actor_type, entry.actor_user_id, entry.actor_address),
        "action": entry.action,
        "target": viewer.target_text(entry.target_type, entry.target_id),
        "outcome": entry.outcome,
    }


@policy("read_audit")
def audit_log(request: HttpRequest) -> HttpResponse:
    """API-031: the audit entries, newest first."""
    if request.method != "GET":
        return HttpResponseNotAllowed(["GET"])
    try:
        filters = viewer.parse_filters(dict(request.GET.lists()))
    except viewer.BadQuery:
        return render_error(request, 400, MESSAGES["msg.err_400"])

    entries = AuditLog.objects.all()
    lower, upper = filters.lower_bound(), filters.upper_bound()
    if lower is not None:
        entries = entries.filter(occurred_at__gte=lower)
    if upper is not None:
        entries = entries.filter(occurred_at__lt=upper)
    if filters.action is not None:
        entries = entries.filter(action=filters.action)

    pages = viewer.page_count(entries.count())
    if filters.page > pages:
        return render_error(request, 400, MESSAGES["msg.err_400"])
    first = (filters.page - 1) * viewer.PAGE_SIZE
    page_rows = entries.order_by("-occurred_at", "-id")[first : first + viewer.PAGE_SIZE]

    older = viewer.query_for(filters, filters.page + 1) if filters.page < pages else None
    newer = viewer.query_for(filters, filters.page - 1) if filters.page > 1 else None
    context = {
        "rows": [_row(entry) for entry in page_rows],
        "empty_text": TEXT["msg.audit_empty"],
        "actions": ACTION_CODES,
        "action": filters.action or "",
        "from_value": filters.start.isoformat() if filters.start else "",
        "to_value": filters.end.isoformat() if filters.end else "",
        "page": filters.page,
        "pages": pages,
        "older_url": f"{PATH}?{older}" if older is not None else None,
        "newer_url": f"{PATH}?{newer}" if newer else (PATH if filters.page > 1 else None),
    }
    return render(request, "audit/list.html", context)
