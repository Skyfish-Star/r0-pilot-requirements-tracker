"""Settings of the running app (MOD-001).

Every secret is read from a file named by a ``*_FILE`` variable (ADR-007). The one public host
name comes from ``TRACKER_PUBLIC_HOST`` (SEC-084); a request with any other Host gets 400.
"""

from __future__ import annotations

import os

from django.core.exceptions import ImproperlyConfigured

from tracker.dbconfig import app_database
from tracker.secretfile import read_secret
from tracker.settings_base import *  # noqa: F403

SECRET_KEY = read_secret("DJANGO_SECRET_KEY_FILE")

_public_host = os.environ.get("TRACKER_PUBLIC_HOST", "")
if not _public_host:
    raise ImproperlyConfigured("TRACKER_PUBLIC_HOST is not set")
ALLOWED_HOSTS = [_public_host]
CSRF_TRUSTED_ORIGINS = [f"https://{_public_host}"]
TRACKER_PROXY_ADDRESS = os.environ.get("TRACKER_PROXY_ADDRESS", "")

DATABASES = {
    "default": app_database(
        user=os.environ.get("DB_APP_USER", "app"),
        password=read_secret("DB_APP_PASSWORD_FILE"),
        host=os.environ.get("DB_HOST", "db"),
        port=os.environ.get("DB_PORT", "3306"),
    ),
}
