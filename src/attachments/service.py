"""The database steps of the upload and of the removal (MOD-007, API-018, API-021, DAT-005,
DAT-006, DAT-015).

Phase A runs in autocommit with no lock: ``record_attempt`` and ``attached_count``. Phase B is
``store``: one short explicit ``atomic()`` that holds no I/O and starts after the worker has
answered and the staging file is on disk. It locks the item row first, re-checks the right on the
locked row (DC-017), counts the not-removed attachments again as a locking read (DC-015), inserts
the row, bumps the item's date, writes the audit entry and registers the rename of the staging
file for ``on_commit`` (DC-018), so a final-path file exists only for a committed row.
"""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from functools import partial
from pathlib import Path
from typing import Any, Final

from django.db import transaction
from django.utils import timezone

import audit
from attachments import files
from attachments.imgclient import Processed
from attachments.models import Attachment, PurgeQueueEntry, UploadAttempt
from items.models import Item
from policy.rules import can

logger = logging.getLogger("tracker.attachments")

MAX_ATTACHMENTS: Final = 5
ATTEMPTS_PER_HOUR: Final = 30
ATTEMPT_WINDOW: Final = timedelta(hours=1)


class RightsLost(Exception):  # noqa: N818 - a signal, not an error type
    """The user may no longer upload to the item as it is now (checked on the locked row)."""


class AttachmentGone(Exception):  # noqa: N818 - a signal, not an error type
    """The attachment was removed by a request that ran first (checked on the locked row)."""


class CountReached(Exception):  # noqa: N818 - a signal, not an error type
    """The item already has five not-removed attachments (checked on the locked row)."""


def record_attempt(user_id: int) -> int:
    """Insert the attempt (autocommit) and return the user's attempts in the last hour.

    The count includes this attempt, so the 31st gives 31. The row stays whatever the request
    does next (DC-009): the caller is a ``non_atomic_requests`` view and runs outside any
    transaction.
    """
    now = timezone.now()
    UploadAttempt.objects.create(user_id=user_id, attempted_at=now)
    return int(
        UploadAttempt.objects.filter(user_id=user_id, attempted_at__gt=now - ATTEMPT_WINDOW).count()
    )


def attached_count(item_id: int) -> int:
    """The not-removed attachments of the item (phase A, a plain read)."""
    return int(Attachment.objects.filter(item_id=item_id, removed_at__isnull=True).count())


def _move_into_place(attachment_id: int, part: Path, final: Path) -> None:
    """The ``on_commit`` rename. A failure leaves a row without a file (DC-018): it is logged."""
    try:
        files.move_into_place(part, final)
    except OSError:
        logger.error("attachment %d: the file could not be moved into place", attachment_id)


def store(user: Any, item_id: int, token: uuid.UUID, image: Processed, part: Path) -> Attachment:
    """Phase B: lock, re-check, count, insert, audit; the rename runs when the commit succeeds."""
    final = files.final_path(token, image.format_code)
    with transaction.atomic():
        item = Item.objects.select_for_update().get(pk=item_id)
        if not can(user, "upload", item):
            raise RightsLost
        locked = Attachment.objects.select_for_update().filter(
            item_id=item_id, removed_at__isnull=True
        )
        if len(list(locked.values_list("pk", flat=True))) >= MAX_ATTACHMENTS:
            raise CountReached
        now = timezone.now()
        attachment: Attachment = Attachment.objects.create(
            item_id=item_id,
            uuid=token,
            format_code=image.format_code,
            size_bytes=len(image.data),
            uploaded_by_id=user.pk,
            uploaded_at=now,
        )
        Item.objects.filter(pk=item_id).update(updated_at=now)
        audit.record("attachment_upload", user, ("attachment", int(attachment.pk)))
        transaction.on_commit(
            partial(_move_into_place, int(attachment.pk), part, final), robust=True
        )
    return attachment


def remove(user: Any, item_id: int, attachment_id: int) -> None:
    """API-021: mark the attachment removed and queue its file for the purge (DAT-005, DAT-006).

    Runs in the request transaction (``ATOMIC_REQUESTS``). The item row is locked first, as the
    upload does, then the attachment row. Both are checked again on the locked rows: a request
    that lost the race to another removal finds the row removed (``AttachmentGone``, 404), and a
    user whose right ended since the policy check is refused (``RightsLost``, 403; DC-017). The
    file stays where it is: only the purge job (INC-12) deletes it, 48 hours after ``queued_at``
    (the database computes ``purge_after``, so no code can queue a shorter delay). The queue
    holds the uuid and the format code, never a path.
    """
    item = Item.objects.select_for_update().get(pk=item_id)
    attachment = (
        Attachment.objects.select_for_update().filter(pk=attachment_id, item_id=item_id).first()
    )
    if attachment is None or attachment.removed_at is not None:
        raise AttachmentGone
    if not can(user, "remove_attachment", item, attachment):
        raise RightsLost
    now = timezone.now()
    Attachment.objects.filter(pk=attachment_id).update(removed_at=now, removed_by_id=user.pk)
    PurgeQueueEntry.objects.create(
        attachment_uuid=attachment.uuid, format_code=attachment.format_code, queued_at=now
    )
    Item.objects.filter(pk=item_id).update(updated_at=now)
    audit.record("attachment_remove", user, ("attachment", attachment_id))
