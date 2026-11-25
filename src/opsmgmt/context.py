"""The backup warning banner of the Admin pages (SCR-005, UC-028, REQ-070).

It runs for every template render but reads the status file only for a signed-in Admin on an
Admin page (a path under ``/manage/``), and never for a user in a forced state.
"""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest

from opsmgmt import backup_status
from opsmgmt.banner import backup_notice
from policy.rules import can

ADMIN_PREFIX = "/manage/"


def backup_banner(request: HttpRequest) -> dict[str, Any]:
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        return {}
    if user.must_change_password or user.must_enrol_mfa:
        return {}
    if not request.path.startswith(ADMIN_PREFIX) or not can(user, "manage_users"):
        return {}
    notice = backup_notice(backup_status.read())
    return {"backup_banner": notice} if notice is not None else {}
