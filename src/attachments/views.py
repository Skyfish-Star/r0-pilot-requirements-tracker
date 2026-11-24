"""Upload, delivery and removal of attachments (API-018 to API-021; MOD-007, ADR-006).

Delivery (API-019, API-020) and removal (API-021) are at the end of this module. Delivery looks
the row up by ``(att_id, item_id)`` in the policy loader (404 for no match, a removed row or an
ID of another item, after authentication), then reads the file from ``files.final_path``: the
path is built from the stored uuid and format code, never from the request.

Upload of an attachment (API-018; MOD-007, ADR-006, DC-002, DC-015, DC-017, DC-018).

The view is ``non_atomic_requests``: phase A (the attempt row, the body, the checks, the worker
call and the staging file) runs in autocommit with no transaction and no lock; only
``service.store`` opens a short ``atomic()``. Check order: authentication, item lookup (404) and
``can(upload)`` (403) in ``@policy``; then the attempt row and the rate (429, before the body is
read); then the CSRF check and the body (413 above the cap, 400 for a missing or extra part);
then the count (400), the quota and free space (400), the empty file (400 type), one worker job
per user (429), the worker (400 type, 503); then phase B (403 if the right is gone, 400 count).

CSRF: the token of a multipart form is read from the body, and Django's middleware would parse
the whole body before this view runs. The view is therefore exempt from the middleware check and
applies the same check (``csrf_protect``) after the rate check, with its own upload handler that
caps the body while it is read. The check is the same one (same token, origin and failure
view); only its place in the order differs.

The staging file is deleted on every path that does not commit (``finally``). After a successful
commit it is renamed by ``on_commit``; if that rename fails the row stays without a file.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseNotAllowed,
    HttpResponseRedirect,
)
from django.views.decorators.csrf import csrf_exempt, csrf_protect

from attachments import files, imgclient, quota, service
from attachments.handlers import FIELD_NAME, CappedUploadHandler
from attachments.models import Attachment
from attachments.panel import panel_response
from attachments.userlock import UserBusy, user_worker_lock
from imgworker import protocol
from items.models import Item
from items.views import item_loader
from policy.decorators import make_attachment_loader, policy
from tracker.errors import DENIAL_ATTRIBUTE, MESSAGES, is_htmx, render_error
from tracker.messages import TEXT

logger = logging.getLogger("tracker.attachments")


def _refuse(request: HttpRequest, status: int, key: str) -> HttpResponse:
    """The error page, or the notice fragment for HTMX, with the text of a message key."""
    return render_error(request, status, TEXT[key])


def _uploaded(request: HttpRequest, item_id: int) -> HttpResponse:
    """302 with the notice, or the attachments panel with the same text for HTMX (DC-006)."""
    if is_htmx(request):
        return panel_response(request, item_id, TEXT["msg.attachment_uploaded"])
    return HttpResponseRedirect(f"/items/{item_id}/?notice=attachment_uploaded")


def _receive(request: HttpRequest, item_id: int) -> HttpResponse:
    """Everything after the rate check: the CSRF check has passed when this runs."""
    user: Any = request.user
    handler: CappedUploadHandler = request.upload_handlers[0]
    uploaded_files = request.FILES  # parses the body through the capped handler
    if handler.too_large:
        return _refuse(request, 413, "msg.upload_size")
    if handler.rejected or len(uploaded_files) != 1 or len(uploaded_files.getlist(FIELD_NAME)) != 1:
        return render_error(request, 400, MESSAGES["msg.err_400"])
    size = handler.size  # the bytes in the temporary file, counted while they were written

    if service.attached_count(item_id) >= service.MAX_ATTACHMENTS:
        return _refuse(request, 400, "msg.upload_count")
    if not quota.allows(size):
        return _refuse(request, 400, "msg.upload_quota")
    if size == 0:  # nothing to decode; the worker protocol reserves length 0 for its ping
        return _refuse(request, 400, "msg.upload_type")

    try:
        with user_worker_lock(user.pk):
            # The bytes are read from the temporary file only now, under the one-job-per-user
            # lock: at most one upload's body per user is in memory, for the length of the call.
            uploaded_files[FIELD_NAME].seek(0)
            image = imgclient.process(uploaded_files[FIELD_NAME].read())
    except UserBusy:
        return _refuse(request, 429, "msg.too_many")
    except imgclient.DecodeFailed:
        return _refuse(request, 400, "msg.upload_type")
    except imgclient.WorkerError as error:  # down, busy, or a reply that broke a rule
        logger.warning("image worker unavailable: %s", type(error).__name__)
        return _refuse(request, 503, "msg.upload_down")

    token = uuid.uuid4()
    part: Path | None = None
    committed = False
    try:
        part = files.write_part(token, image.data)
        try:
            service.store(user, item_id, token, image, part)
        except service.RightsLost:
            setattr(request, DENIAL_ATTRIBUTE, ("item", item_id))
            raise PermissionDenied from None
        except service.CountReached:
            return _refuse(request, 400, "msg.upload_count")
        committed = True
    finally:
        if part is not None and not committed:
            files.discard(part)
    return _uploaded(request, item_id)


_checked_receive = csrf_protect(_receive)


def _upload(request: HttpRequest, item_id: int) -> HttpResponse:
    """API-018: one image for an item. Phase A has no transaction and no lock."""
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    user: Any = request.user
    request.upload_handlers = [CappedUploadHandler(request)]  # before anything reads the body
    if service.record_attempt(user.pk) > service.ATTEMPTS_PER_HOUR:
        return _refuse(request, 429, "msg.too_many")
    handler = request.upload_handlers[0]
    try:
        response: HttpResponse = _checked_receive(request, item_id)
    finally:
        handler.close()  # the temporary file is deleted on every path
    return response


# ``non_atomic_requests`` marks the view for ``ATOMIC_REQUESTS`` (DC-015); ``policy`` copies the
# mark to its wrapper. The same CSRF check as the middleware's runs inside the view, after the
# rate check (module docstring), so the middleware check is switched off for this one view.
_non_atomic: Callable[..., HttpResponse] = transaction.non_atomic_requests(_upload)
_declared: Callable[..., HttpResponse] = policy("upload", loader=item_loader)(_non_atomic)
attachment_upload: Callable[..., HttpResponse] = csrf_exempt(_declared)


# --- API-019 and API-020: delivery -------------------------------------------------------------

CONTENT_TYPES: dict[int, str] = {
    protocol.FORMAT_PNG: "image/png",
    protocol.FORMAT_JPEG: "image/jpeg",
    protocol.FORMAT_WEBP: "image/webp",
    protocol.FORMAT_GIF: "image/gif",
}
# The policy of both delivery routes: nothing may load and the document is sandboxed (SD-04,
# ADR-006). The page policy of the header middleware does not replace it: that middleware only
# sets a header that the response does not carry already.
DELIVERY_CSP = "default-src 'none'; sandbox"


def _find_item(item_id: int) -> Item | None:
    item: Item | None = Item.objects.filter(pk=item_id).first()
    return item


def _find_attachment(att_id: int, item_id: int) -> Attachment | None:
    """One query on ``(att_id, item_id)``; a removed row is no match (SEC-028)."""
    attachment: Attachment | None = Attachment.objects.filter(
        pk=att_id, item_id=item_id, removed_at__isnull=True
    ).first()
    return attachment


attachment_loader = make_attachment_loader(_find_item, _find_attachment)


def _deliver(request: HttpRequest, attachment: Attachment, disposition: str) -> HttpResponse:
    """The file with the allowlisted type and the fixed headers; 404 when the file is missing.

    A committed row whose file is missing (the rename failed, DC-018) answers the generic 404;
    the ERROR line was written when the rename failed. The body is read in one piece (at most
    12,000,000 bytes) so that no file name reaches a header. Nothing from the request is used.
    """
    if request.method != "GET":
        return HttpResponseNotAllowed(["GET"])
    path = files.final_path(attachment.uuid, attachment.format_code)
    try:
        data = path.read_bytes()
    except OSError:
        return render_error(request, 404, MESSAGES["msg.err_404"])
    response = HttpResponse(data, content_type=CONTENT_TYPES[attachment.format_code])
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Disposition"] = disposition
    response["Content-Security-Policy"] = DELIVERY_CSP
    response["Cache-Control"] = "no-store"
    return response


@policy("view_attachment", loader=attachment_loader)
def attachment_inline(request: HttpRequest, item_id: int, att_id: int) -> HttpResponse:
    """API-019: the image for the thumbnail, ``Content-Disposition: inline``."""
    return _deliver(request, request.policy_attachment, "inline")


@policy("view_attachment", loader=attachment_loader)
def attachment_download(request: HttpRequest, item_id: int, att_id: int) -> HttpResponse:
    """API-020: the same file as a download with a generated name (SEC-040)."""
    attachment: Attachment = request.policy_attachment
    name = f"attachment-{attachment.pk}.{files.EXTENSIONS[attachment.format_code]}"
    return _deliver(request, attachment, f'attachment; filename="{name}"')


# --- API-021: removal --------------------------------------------------------------------------


@policy("remove_attachment", loader=attachment_loader)
def attachment_remove(request: HttpRequest, item_id: int, att_id: int) -> HttpResponse:
    """API-021: mark the row removed and queue its file for the purge 48 hours later.

    The policy has checked the right on the item as loaded; ``service.remove`` checks it again on
    the locked rows. The file is not deleted here (the purge job of MOD-013 does that).
    """
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    try:
        service.remove(request.user, item_id, att_id)
    except service.AttachmentGone:
        raise Http404 from None  # another removal ran first: the row is gone for this request
    except service.RightsLost:
        setattr(request, DENIAL_ATTRIBUTE, ("attachment", att_id))
        raise PermissionDenied from None
    if is_htmx(request):
        return panel_response(request, item_id, TEXT["msg.attachment_removed"])
    return HttpResponseRedirect(f"/items/{item_id}/?notice=attachment_removed")
