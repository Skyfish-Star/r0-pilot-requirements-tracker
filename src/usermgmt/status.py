"""The Admin status screen (API-032, MOD-005, SCR-015, UC-028, REQ-070, SEC-027).

It shows the backup warning (``msg.backup_warning`` or ``msg.backup_none``, with the time of the
last success) and the restore history: the time of the latest ``restore_post`` and of the latest
``restore_detected`` audit entry, or "none recorded" (DC-008). The live restore state is not shown:
while it is not ``clear`` the restore gate answers 503 to every route, so this screen cannot be
reached. Read only: nothing is changed, and nothing from the request is used.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from django.db.models import Max
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from audit.models import AuditLog
from opsmgmt import backup_status
from opsmgmt.banner import backup_notice, timed
from policy.decorators import policy
from tracker.messages import TEXT
from usermgmt.common import wrong_method


def _latest(action: str) -> datetime | None:
    """Time of the newest ``success`` entry of ``action``.

    ``post_restore`` also writes ``restore_post`` with the outcome ``refused`` for each item it
    did not apply, and for a ``--skip-replay`` run; only the entry that ends a restore counts.
    """
    moment: datetime | None = AuditLog.objects.filter(action=action, outcome="success").aggregate(
        latest=Max("occurred_at")
    )["latest"]
    return moment


def _line(key: str, none_key: str, moment: datetime | None) -> dict[str, Any]:
    if moment is None:
        return {"text": TEXT[none_key], "timed": None}
    return {"text": None, "timed": timed(key, moment)}


@policy("manage_users")
def status_view(request: HttpRequest) -> HttpResponse:
    """API-032: backup warning and restore history for the Admin."""
    if (refused := wrong_method(request, ["GET"])) is not None:
        return refused
    status = backup_status.read()
    context = {
        "backup": backup_notice(status),
        "last_success": status.last_success,
        "restore_last": _line("msg.restore_last", "msg.restore_last_none", _latest("restore_post")),
        "detect_last": _line(
            "msg.detect_last", "msg.detect_last_none", _latest("restore_detected")
        ),
    }
    return render(request, "usermgmt/status.html", context)
