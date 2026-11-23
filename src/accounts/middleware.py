"""Session user and forced-state middleware (MOD-004, SEC-008, REQ-040, REQ-049).

``SessionUserMiddleware`` loads ``request.user`` from the ``uid`` in the session payload on every
request, so the role and the enabled flag are always current ("role is read per request"). A
session whose user is gone, disabled or anonymised is ended at once.

``ForcedStateMiddleware`` allows a user with the must-change flag only the password screen and
logout, then an Admin without TOTP only the enrolment screen and logout, then everything
(deny by default, ADR-002).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from django.http import HttpRequest, HttpResponse, HttpResponseRedirect

from accounts.models import AnonymousUser, User
from tracker.errors import is_htmx

LOGOUT_PATH: Final = "/logout"
PW_CHANGE_PATH: Final = "/account/password"
ENROL_PATH: Final = "/account/mfa/enrol"


class SessionUserMiddleware:
    """Attach ``request.user``: the signed-in account, or the anonymous placeholder."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        request.user = AnonymousUser()
        uid = request.session.get("uid")
        if isinstance(uid, int) and not isinstance(uid, bool):
            user = User.objects.filter(pk=uid, is_enabled=True, anonymised=False).first()
            if user is None:
                request.session.flush()
            else:
                request.user = user
        return self.get_response(request)


def _redirect(request: HttpRequest, target: str) -> HttpResponse:
    if is_htmx(request):
        response = HttpResponse(status=401)
        response["HX-Redirect"] = target
        return response
    return HttpResponseRedirect(target)


class ForcedStateMiddleware:
    """Send a user in a forced state to the one screen that resolves it."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        user = request.user
        if getattr(user, "is_authenticated", False) and request.path != LOGOUT_PATH:
            if user.must_change_password and request.path != PW_CHANGE_PATH:
                return _redirect(request, PW_CHANGE_PATH)
            if not user.must_change_password and user.must_enrol_mfa and request.path != ENROL_PATH:
                return _redirect(request, ENROL_PATH)
        return self.get_response(request)
