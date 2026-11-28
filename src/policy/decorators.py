"""The ``@policy`` decorator and its loaders (MOD-002, ADR-004, SEC-023, SEC-028).

Check order of every view (software design, "Status order and silent cases"): authentication
(302, or 401 with ``HX-Redirect`` for HTMX), then object lookup (404, in the loader), then
``can()`` (403). The view never tests a role itself.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any, Final
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect

from policy.rules import ACTIONS, can
from sessions_app.helpers import safe_next
from tracker.errors import DENIAL_ATTRIBUTE, is_htmx

LOGIN_PATH: Final = "/login"
ITEM_ATTRIBUTE: Final = "policy_item"
ATTACHMENT_ATTRIBUTE: Final = "policy_attachment"

View = Callable[..., HttpResponse]
Loader = Callable[..., tuple[Any, Any]]


def _page_the_user_was_on(request: HttpRequest) -> str:
    """The GET path to return to after login (SD-06); for a POST the page the form was on."""
    if request.method in ("GET", "HEAD"):
        candidate = request.get_full_path()
    else:
        source = request.headers.get("HX-Current-URL") or request.headers.get("Referer") or ""
        parts = urlsplit(source)
        candidate = parts.path + (f"?{parts.query}" if parts.query else "") if parts.path else ""
    return safe_next(candidate)


def session_has_ended(request: HttpRequest) -> bool:
    """True when the browser sent a session cookie but no live session exists for it (VD-17).

    A request without the cookie (a first visit) is never "ended". Reading ``get`` only loads the
    session: it creates no session and sets no cookie. After a miss, or a ``flush()`` earlier in
    the same request, ``session_key`` is None while the cookie was sent. A live anonymous session
    (the login page's CSRF session) keeps its key and so is not "ended".
    """
    if settings.SESSION_COOKIE_NAME not in request.COOKIES:
        return False
    session = getattr(request, "session", None)
    if session is None:
        return True
    session.get("uid")  # make sure a lazy session has been loaded (a miss clears the key)
    return session.session_key is None


def login_redirect(request: HttpRequest) -> HttpResponse:
    """302 to the login page, or 401 with ``HX-Redirect`` for an HTMX request (REQ-057)."""
    query: dict[str, str] = {"reason": "session_expired"} if session_has_ended(request) else {}
    target = _page_the_user_was_on(request)
    if target != "/":
        query = {"next": target, **query}
    location = f"{LOGIN_PATH}?{urlencode(query)}" if query else LOGIN_PATH
    if is_htmx(request):
        response = HttpResponse(status=401)
        response["HX-Redirect"] = location
        return response
    return HttpResponseRedirect(location)


def make_attachment_loader(
    find_item: Callable[[Any], Any], find_attachment: Callable[[Any, Any], Any]
) -> Loader:
    """Build a loader for the routes ``/items/<item_id>/attachments/<att_id>/...`` (SEC-028).

    ``find_item(item_id)`` returns the item or None. ``find_attachment(att_id, item_id)`` looks
    the attachment up by the pair and returns None when it belongs to another item. Either miss
    is a 404 before ``can()`` runs, so an ID of another item reveals nothing.
    """

    def load(**kwargs: Any) -> tuple[Any, Any]:
        item = find_item(kwargs["item_id"])
        if item is None:
            raise Http404
        attachment = find_attachment(kwargs["att_id"], kwargs["item_id"])
        if attachment is None:
            raise Http404
        return item, attachment

    return load


def policy(action: str, loader: Loader | None = None) -> Callable[[View], View]:
    """Declare the one policy action of a view and enforce it before the view runs.

    ``loader(**url_kwargs)`` resolves the item and the attachment (a 404 is raised there). The
    resolved objects are put on the request as ``policy_item`` and ``policy_attachment``.
    """
    if action not in ACTIONS:
        raise ValueError("unknown policy action")

    def decorate(view: View) -> View:
        @functools.wraps(view)
        def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
            user = getattr(request, "user", None)
            if user is None or not getattr(user, "is_authenticated", False):
                return login_redirect(request)
            item, attachment = loader(**kwargs) if loader is not None else (None, None)
            if not can(user, action, item, attachment):
                target = None
                if attachment is not None:
                    target = ("attachment", attachment.pk)
                elif item is not None:
                    target = ("item", item.pk)
                setattr(request, DENIAL_ATTRIBUTE, target)
                raise PermissionDenied
            setattr(request, ITEM_ATTRIBUTE, item)
            setattr(request, ATTACHMENT_ATTRIBUTE, attachment)
            return view(request, *args, **kwargs)

        wrapper.policy_action = action  # type: ignore[attr-defined]
        return wrapper

    return decorate
