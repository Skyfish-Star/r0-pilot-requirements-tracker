"""The attachments panel (SCR-010, API-018, API-021; MOD-007).

One context for the page (API-011) and for the fragments that answer an upload or a removal
under HTMX. Each row carries only what the template needs: the attachment ID (the URLs are built
from the item ID and this ID), its position for the alt text and whether the user may remove it.
No file name or path exists anywhere (SEC-040). The remove button is shown exactly when
``can(remove_attachment)`` allows it, the upload form exactly when ``can(upload)`` allows it and
fewer than five attachments are listed; the server checks both again on the request.
"""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from attachments.models import Attachment
from attachments.service import MAX_ATTACHMENTS
from items.models import Item
from policy.rules import can
from tracker.messages import TEXT

ACCEPT = "image/png,image/jpeg,image/webp,image/gif"


def panel_context(user: Any, item: Item) -> dict[str, Any]:
    """What the panel shows ``user`` for ``item`` as it is now (the not-removed attachments)."""
    attachments = Attachment.objects.filter(item_id=item.pk, removed_at__isnull=True).order_by("id")
    rows = [
        {
            "id": attachment.pk,
            "number": number,
            "can_remove": can(user, "remove_attachment", item, attachment),
        }
        for number, attachment in enumerate(attachments, start=1)
    ]
    allowed = can(user, "upload", item)
    return {
        "panel": {
            "rows": rows,
            "count": len(rows),
            "limit": MAX_ATTACHMENTS,
            "show_upload": allowed and len(rows) < MAX_ATTACHMENTS,
            "show_full": allowed and len(rows) >= MAX_ATTACHMENTS,
            "accept": ACCEPT,
        },
        "no_attachments_text": TEXT["msg.no_attachments"],
        "upload_count_text": TEXT["msg.upload_count"],
    }


def panel_response(request: HttpRequest, item_id: int, notice_text: str) -> HttpResponse:
    """The panel as it is now, with a confirmation in the notice area (HTMX answer, DC-006)."""
    item = Item.objects.get(pk=item_id)
    context = panel_context(request.user, item)
    context.update({"item": item, "notice_text": notice_text, "error_text": None})
    response = render(request, "attachments/_panel_response.html", context)
    response["Cache-Control"] = "no-store"
    return response
