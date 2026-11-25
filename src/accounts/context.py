"""Template context processors of the page shell (MOD-004, SCR-005, SEC-022).

``account_menu`` serves every authenticated page, including full-page responses to HTMX
requests. It reads no table: the user was loaded once by ``SessionUserMiddleware``. A user in a
forced state (must change password, must enrol) gets the logout target only. The CSRF token
comes from Django's own ``csrf`` processor (``{% csrf_token %}``). ``notice`` turns the
``?notice=`` value into a fixed text through the allowlist of ``message_code`` (SEC-031).
"""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest

from policy.rules import can
from sessions_app.helpers import message_code
from tracker.messages import text_for

LOGOUT_URL = "/logout"
PW_CHANGE_URL = "/account/password"
ENROL_URL = "/account/mfa/enrol"
END_OTHERS_URL = "/account/sessions/end-others"
USERS_URL = "/manage/users/"
AUDIT_URL = "/manage/audit"
STATUS_URL = "/manage/status"
ITEMS_URL = "/items/"
CAPTURE_URL = "/items/new"


def account_menu(request: HttpRequest) -> dict[str, Any]:
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        return {}
    forced = bool(user.must_change_password or user.must_enrol_mfa)
    menu: dict[str, Any] = {
        "display_name": user.display_name,
        "forced": forced,
        "logout_url": LOGOUT_URL,
    }
    if not forced:
        menu["change_password_url"] = PW_CHANGE_URL
        menu["enrol_url"] = ENROL_URL
        menu["end_others_url"] = END_OTHERS_URL
        menu["items_url"] = ITEMS_URL  # the nav links "Items" and "Capture item" of SCR-005
        menu["capture_url"] = CAPTURE_URL
        if can(user, "manage_users"):
            menu["users_url"] = USERS_URL  # the Admin entry of SCR-005
            menu["status_url"] = STATUS_URL  # the "Status" entry of SCR-005 (API-032)
        if can(user, "read_audit"):
            menu["audit_url"] = AUDIT_URL  # the "Audit log" entry of UC-027
    return {"account": menu}


def notice(request: HttpRequest) -> dict[str, Any]:
    """The fixed text for an allowlisted ``notice`` query value, else nothing."""
    return {"notice_text": text_for(message_code("notice", request.GET.get("notice")))}
