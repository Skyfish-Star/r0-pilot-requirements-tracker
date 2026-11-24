"""Error pages, notice fragments, 409 conflicts and their message table (MOD-001, SCR-016).

Every error answer carries one generic message and an error ID, never a stack trace, path or
setting (SEC-035). The error ID is also written to the log so the operator can find the line.
For an HTMX request the answer is the notice-area fragment with ``X-Error-Fragment: 1``; the
script ``app.js`` swaps it into the notice area (convention "HTMX refusals", DC-004).
"""

from __future__ import annotations

import logging
import secrets
from typing import Any

from django.http import HttpRequest, HttpResponse
from django.template.loader import render_to_string

from tracker.messages import TEXT

logger = logging.getLogger("tracker.errors")

# Request attribute set only by RestoreGateMiddleware (INC-13), never read from the request, so
# the 503 handler can tell the restore gate from any other 503 (UX issue 23e).
RESTORE_GATE_ATTRIBUTE = "tracker_restore_gate"

# Request attribute set by ``@policy`` when a signed-in user is refused. Its value is the audit
# target (``("item", id)``, ``("attachment", id)``) or None. Never read from the request data.
DENIAL_ATTRIBUTE = "tracker_policy_denial"

# Texts from ux-design.md. The error ID is appended by the renderer.
MESSAGES: dict[str, str] = {
    "msg.err_400": "The request could not be processed.",
    "msg.err_403": "You do not have permission to do this.",
    "msg.err_404": "This page or item does not exist.",
    "msg.err_429": "Too many requests. Wait a moment and try again.",
    "msg.err_500": "Something went wrong on the server.",
    "msg.err_503": "The service is not available right now. Try again later.",
    "msg.err_503_restore": (
        "The service is unavailable while it is being restored. Contact the operator."
    ),
    "msg.request_failed": "The request failed, reload the page",
}

# The one table of 409 texts, keyed by the ConflictError code (software design, "Error handling").
conflict_messages: dict[str, str] = {
    "stale": "Someone else changed this item. Reload to see the latest version. "
    "Your changes were not saved.",
    "already_submitted": "This form was already submitted or has expired. "
    "Check the user list before trying again.",
    "confirm_expired": "This confirmation has expired or was already used. "
    "Open the confirmation again.",
    "already_enrolled": "An authenticator app is already set up for your account.",
}

_HEADINGS: dict[int, str] = {
    400: "Request not processed",
    403: "Not allowed",
    404: "Not found",
    409: "Conflict",
    413: "Request too large",
    429: "Too many requests",
    500: "Server error",
    503: "Service unavailable",
}

MASCOT_BY_STATUS = {503: "sleeping"}


class ConflictError(Exception):
    """Raised by a view or by the token helpers; rendered as 409 by ``ConflictMiddleware``.

    The code is chosen by the endpoint from the fixed allowlist, never from the request.
    """

    def __init__(self, code: str) -> None:
        if code not in conflict_messages:
            raise ValueError("unknown conflict code")
        super().__init__(code)
        self.code = code


def new_error_id() -> str:
    """Return a short random ID shown to the user and written to the log."""
    return secrets.token_hex(6)


def is_htmx(request: HttpRequest) -> bool:
    header: str | None = request.headers.get("HX-Request")
    return header == "true"


def _signed_in(request: HttpRequest) -> bool:
    user = getattr(request, "user", None)
    return bool(getattr(user, "is_authenticated", False))


def render_error(request: HttpRequest, status: int, text: str) -> HttpResponse:
    """Render an error answer: a full page, or the notice fragment for an HTMX request."""
    error_id = new_error_id()
    logger.warning("response %s", status, extra={"error_id": error_id})
    context: dict[str, Any] = {
        "status": status,
        "heading": _HEADINGS.get(status, "Error"),
        "message": text,
        "error_id": error_id,
        "signed_in": _signed_in(request),
    }
    if is_htmx(request):
        body = render_to_string("errors/notice.html", context)
        response = HttpResponse(body, status=status)
        response["X-Error-Fragment"] = "1"
    else:
        response = HttpResponse(render_to_string("errors/error.html", context), status=status)
    response["Cache-Control"] = "no-store"
    if status == 429:
        response["Retry-After"] = "60"
    return response


def handler400(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    return render_error(request, 400, MESSAGES["msg.err_400"])


def _audit_denial(request: HttpRequest) -> None:
    """Write `access_denied` for an authenticated 403 after the request transaction (RI-05).

    Only a refusal raised by ``@policy`` sets the attribute, so a CSRF failure or a 403 of an
    anonymous request writes nothing.
    """
    if not hasattr(request, DENIAL_ATTRIBUTE) or not _signed_in(request):
        return
    from audit.writer import record_after_refusal

    record_after_refusal("access_denied", request.user, getattr(request, DENIAL_ATTRIBUTE))


# The two rank routes (API-016, API-017) show `msg.rank_failed` for a 403 or 500 under HTMX
# (ux-design.md, Notice area table; TC-265, TC-266). The route comes from the resolver, never
# from the request data.
_RANK_ROUTES = frozenset({"item_rank", "item_move"})


def _is_rank_fragment(request: HttpRequest) -> bool:
    match = getattr(request, "resolver_match", None)
    return is_htmx(request) and match is not None and match.url_name in _RANK_ROUTES


def handler403(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    _audit_denial(request)
    text = TEXT["msg.rank_failed"] if _is_rank_fragment(request) else MESSAGES["msg.err_403"]
    return render_error(request, 403, text)


def handler404(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    return render_error(request, 404, MESSAGES["msg.err_404"])


def csrf_failure(request: HttpRequest, reason: str = "") -> HttpResponse:
    """``CSRF_FAILURE_VIEW``: the generic 403 page; the reason is never shown or logged.

    The CSRF secret lives in the session (SD-04), so a form POST after the session expired fails
    the check before ``@policy`` runs. When no user is signed in and the route is not public,
    answer as the policy does for an expired session (REQ-057, CD-06): 302 to the login page,
    or 401 with ``HX-Redirect`` for HTMX. Nothing is stored and no audit entry is written. The
    public login, login code and logout forms keep the 403 (SEC-022).
    """
    from policy.decorators import login_redirect
    from policy.middleware import PUBLIC_VIEW_NAMES

    match = getattr(request, "resolver_match", None)
    if not _signed_in(request) and match is not None and match.url_name not in PUBLIC_VIEW_NAMES:
        return login_redirect(request)
    return render_error(request, 403, MESSAGES["msg.err_403"])


def handler429(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    return render_error(request, 429, MESSAGES["msg.err_429"])


def handler500(request: HttpRequest) -> HttpResponse:
    text = TEXT["msg.rank_failed"] if _is_rank_fragment(request) else MESSAGES["msg.err_500"]
    return render_error(request, 500, text)


def handler503(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    """The text follows only the marker the restore gate sets on the request itself."""
    key = (
        "msg.err_503_restore" if getattr(request, RESTORE_GATE_ATTRIBUTE, False) else "msg.err_503"
    )
    return render_error(request, 503, MESSAGES[key])


def handler409(request: HttpRequest, error: ConflictError) -> HttpResponse:
    return render_error(request, 409, conflict_messages[error.code])
