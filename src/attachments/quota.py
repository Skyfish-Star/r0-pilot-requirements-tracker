"""Upload quota and free-space check (MOD-007, SEC-092, REQ-060).

Decimal bytes, as the design fixes them: 12 GB is 12,000,000,000 and 10 GB is 10,000,000,000.
Used space is the sum of ``size_bytes`` of the not-removed attachments plus the removed ones whose
file is still queued for the 48-hour purge. The new file counts with its uploaded size (the size
after the re-encode is not known yet). The free-space floor applies to the volume of the
attachment root and does not count the new file.
"""

from __future__ import annotations

import shutil
from typing import Final

from django.db.models import Q, Sum

from attachments.files import attachment_root
from attachments.models import Attachment, PurgeQueueEntry

QUOTA_BYTES: Final = 12_000_000_000
FREE_FLOOR_BYTES: Final = 10_000_000_000


def used_bytes() -> int:
    """Bytes held by stored attachments, removed files not yet purged included."""
    queued = PurgeQueueEntry.objects.values("attachment_uuid")
    total = Attachment.objects.filter(Q(removed_at__isnull=True) | Q(uuid__in=queued)).aggregate(
        total=Sum("size_bytes")
    )["total"]
    return int(total or 0)


def free_bytes() -> int:
    """Free bytes on the volume of the attachment root."""
    return int(shutil.disk_usage(attachment_root()).free)


def allows(size: int) -> bool:
    """True when a file of ``size`` bytes fits the quota and the free-space floor."""
    if free_bytes() < FREE_FLOOR_BYTES:
        return False
    return used_bytes() + size <= QUOTA_BYTES
