"""The backup and restore texts of the Admin pages (API-032, SCR-005, SCR-015, UC-028, REQ-070).

``msg.backup_warning`` and the two restore lines hold a time. The time is rendered as a
``<time datetime>`` element, which ``app.js`` converts to the browser's zone, with the UTC text as
the fallback and also printed visibly (NFR-012). A template cannot put markup into a message
(``|safe`` is banned), so the fixed text is split at its two placeholders and the template writes
the element between the three parts; the wording stays in ``tracker.messages``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from items.templatetags.itemtags import utc_iso, utc_text
from opsmgmt import backup_status
from tracker.messages import TEXT


def timed(key: str, moment: datetime) -> dict[str, str]:
    """The parts of the message ``key`` around its two times, and the time itself."""
    before, rest = TEXT[key].split("{local_time}", 1)
    between, after = rest.split("{utc_time}", 1)
    return {
        "before": before,
        "between": between,
        "after": after,
        "iso": utc_iso(moment),
        "utc": utc_text(moment),
    }


def backup_notice(status: backup_status.BackupStatus) -> dict[str, Any] | None:
    """What the Admin screen and the banner show for ``status``, or None when all is well."""
    if status.state == backup_status.NONE or status.last_success is None:
        return {"text": TEXT["msg.backup_none"], "timed": None}
    if status.state == backup_status.WARNING:
        return {"text": None, "timed": timed("msg.backup_warning", status.last_success)}
    return None
