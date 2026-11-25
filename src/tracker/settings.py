"""Settings of the running app (MOD-001).

Every secret is read from a file named by a ``*_FILE`` variable (ADR-007). The one public host
name comes from ``TRACKER_PUBLIC_HOST`` (SEC-084); a request with any other Host gets 400. The
proxy's fixed address comes from ``TRACKER_PROXY_ADDRESS`` and must be a valid IP address: without
it every client would share the proxy's address, one throttle key and one audit address (SEC-005,
SEC-067, SR-005). Both values fail closed: the app does not start without them.
"""

from __future__ import annotations

import ipaddress
import os

from django.core.exceptions import ImproperlyConfigured

from tracker.dbconfig import app_database
from tracker.secretfile import read_optional_secret, read_secret
from tracker.settings_base import *  # noqa: F403

SECRET_KEY = read_secret("DJANGO_SECRET_KEY_FILE")

_public_host = os.environ.get("TRACKER_PUBLIC_HOST", "")
if not _public_host:
    raise ImproperlyConfigured("TRACKER_PUBLIC_HOST is not set")
ALLOWED_HOSTS = [_public_host]
CSRF_TRUSTED_ORIGINS = [f"https://{_public_host}"]
_proxy_address = os.environ.get("TRACKER_PROXY_ADDRESS", "").strip()
if not _proxy_address:
    raise ImproperlyConfigured("TRACKER_PROXY_ADDRESS is not set")
try:
    ipaddress.ip_address(_proxy_address)
except ValueError:
    raise ImproperlyConfigured("TRACKER_PROXY_ADDRESS is not a valid IP address") from None
TRACKER_PROXY_ADDRESS = _proxy_address
TRACKER_LEDGER_PATH = os.environ.get("TRACKER_LEDGER_PATH", TRACKER_LEDGER_PATH)  # noqa: F405
TRACKER_ATTACHMENT_ROOT = os.environ.get(
    "TRACKER_ATTACHMENT_ROOT",
    TRACKER_ATTACHMENT_ROOT,  # noqa: F405
)
TRACKER_IMGWORKER_SOCKET = os.environ.get(
    "TRACKER_IMGWORKER_SOCKET",
    TRACKER_IMGWORKER_SOCKET,  # noqa: F405
)

# Keys for the TOTP secrets and the recovery codes (ADR-002, ADR-007, SEC-011, SEC-052). Newest
# first; a previous key exists only during a rotation (MultiFernet decrypts with any of them,
# a recovery code is checked against the current and the previous key).
TRACKER_ENCRYPTION_KEYS = tuple(
    key
    for key in (
        read_secret("APP_ENCRYPTION_KEY_FILE"),
        read_optional_secret("APP_ENCRYPTION_KEY_PREVIOUS_FILE"),
    )
    if key is not None
)
TRACKER_RECOVERY_KEYS = tuple(
    key
    for key in (
        read_secret("RECOVERY_CODE_KEY_FILE"),
        read_optional_secret("RECOVERY_CODE_KEY_PREVIOUS_FILE"),
    )
    if key is not None
)

DATABASES = {
    "default": app_database(
        user=os.environ.get("DB_APP_USER", "app"),
        password=read_secret("DB_APP_PASSWORD_FILE"),
        host=os.environ.get("DB_HOST", "db"),
        port=os.environ.get("DB_PORT", "3306"),
    ),
}
