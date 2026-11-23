"""Client address, redirect-target validation and message-code allowlists (MOD-003).

``client_address`` is the only reader of the client address (ADR-013, SEC-067) and ``safe_next``
the only place that validates a post-login redirect target (SD-06, SEC-031). Both are pure
functions of their arguments and the settings.
"""

from __future__ import annotations

import ipaddress
from typing import Final
from urllib.parse import urlsplit

from django.conf import settings
from django.http import HttpRequest
from django.urls import Resolver404, resolve
from django.utils.http import url_has_allowed_host_and_scheme

NEXT_MAX_LENGTH: Final = 200
DEFAULT_NEXT: Final = "/"
# Routed views a `next` value may never point at (API-003). Static files are not routed.
_NEXT_REFUSED_URL_NAMES: Final = frozenset({"login", "login_code", "logout", "static"})

# `reason` on /login (API-003) and `notice` on authenticated pages (table "Confirmation notice
# codes"). Each code selects a fixed message key; the message text never takes a value from the
# request. Message keys of the reasons follow the pattern of the notice table (assumption).
REASON_CODES: Final = {
    "session_expired": "msg.session_expired",
    "logged_out": "msg.logged_out",
    "login_timeout": "msg.login_timeout",
}
NOTICE_CODES: Final = {
    "others_ended": "msg.others_ended",
    "pw_changed": "msg.pw_changed",
    "item_created": "msg.item_created",
    "item_saved": "msg.item_saved",
    "status_changed": "msg.status_changed",
    "attachment_uploaded": "msg.attachment_uploaded",
    "attachment_removed": "msg.attachment_removed",
    "user_updated": "msg.user_updated",
}


def message_code(kind: str, value: object) -> str | None:
    """Return the message key for an allowlisted ``reason`` or ``notice`` value, else None."""
    table = {"reason": REASON_CODES, "notice": NOTICE_CODES}.get(kind)
    if table is None or not isinstance(value, str):
        return None
    return table.get(value)


def safe_next(value: object) -> str:
    """Return ``value`` when it is a safe in-site redirect target, else ``/`` (SD-06).

    Rules (API-003): one leading ``/`` (not ``//`` or ``/\\``), no backslash, control character,
    scheme or host, at most 200 characters, resolving to a routed view other than login, login
    code, logout and static, and acceptable to ``url_has_allowed_host_and_scheme`` with no
    allowed host.
    """
    if not isinstance(value, str) or not value or len(value) > NEXT_MAX_LENGTH:
        return DEFAULT_NEXT
    if not value.startswith("/") or value.startswith(("//", "/\\")) or "\\" in value:
        return DEFAULT_NEXT
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        return DEFAULT_NEXT
    if not url_has_allowed_host_and_scheme(value, allowed_hosts=None):
        return DEFAULT_NEXT
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        return DEFAULT_NEXT
    try:
        match = resolve(parts.path)
    except Resolver404:
        return DEFAULT_NEXT
    if match.url_name in _NEXT_REFUSED_URL_NAMES:
        return DEFAULT_NEXT
    return value


def _normalise(text: str) -> str | None:
    try:
        return str(ipaddress.ip_address(text.strip()))
    except ValueError:
        return None


def client_address(request: HttpRequest) -> str | None:
    """Return the client address as text, or None when the connection has no valid address.

    ``X-Forwarded-For`` is read only when the TCP peer is the configured proxy address
    (``TRACKER_PROXY_ADDRESS``); the proxy overwrites the header, so it holds one address. A
    header that is not a single valid address is ignored and the peer address is returned.
    """
    peer = _normalise(str(request.META.get("REMOTE_ADDR", "")))
    proxy = _normalise(str(getattr(settings, "TRACKER_PROXY_ADDRESS", "")))
    if peer is not None and proxy is not None and peer == proxy:
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
        if isinstance(forwarded, str):
            candidate = _normalise(forwarded)
            if candidate is not None:
                return candidate
    return peer


def pack_address(text: str) -> bytes:
    """Return the packed form (4 or 16 bytes) stored in the audit and throttle tables."""
    return ipaddress.ip_address(text).packed
