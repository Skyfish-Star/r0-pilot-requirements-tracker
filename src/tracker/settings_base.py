"""Settings shared by the app, the tests and nothing else (MOD-001, ADR-001).

This module holds no secret, no database account and no host name. ``tracker.settings`` (app),
``tracker.settings_test`` (tests) add those. ``tracker.settings_maint`` does not use this module.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent  # the ``src`` folder

DEBUG = False

INSTALLED_APPS = [
    "django.contrib.staticfiles",
    "static_client",
    "sessions_app",
    "audit",
    "accounts",
    "items",
    "attachments",
    "usermgmt",
    "opsmgmt",
]

# Order matters. The header middleware is outermost so that every response, including the
# 400 for a bad Host and the static files of WhiteNoise, carries the fixed headers (API-002).
# Sessions come before the absolute-timeout and rate-limit middleware, which read the session
# row. ``SessionUserMiddleware`` and ``ForcedStateMiddleware`` (INC-03) follow the rate limiter.
# The restore gate (INC-13, MOD-001) is right after WhiteNoise and in front of everything else, so
# a closed gate answers 503 on every route except ``/static/`` before any session, user or view
# is touched (CD-14: static files are public build assets, and the 503 page needs its stylesheet;
# ``/healthz`` is answered even earlier, by the WSGI wrapper).
# The deny-by-default check runs last because it needs the resolved view (SEC-023).
MIDDLEWARE = [
    "tracker.middleware.SecurityHeadersMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "tracker.restore_gate.RestoreGateMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "sessions_app.middleware.AbsoluteTimeoutMiddleware",
    "sessions_app.middleware.RateLimitMiddleware",
    "accounts.middleware.SessionUserMiddleware",
    "accounts.middleware.ForcedStateMiddleware",
    "tracker.middleware.ConflictMiddleware",
    "django.middleware.common.CommonMiddleware",
    "tracker.middleware.ChunkedUploadGuardMiddleware",  # VD-27: before the CSRF check
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "policy.middleware.DenyByDefaultMiddleware",
]

ROOT_URLCONF = "tracker.urls"
WSGI_APPLICATION = "tracker.wsgi.application"

TEMPLATES: list[dict[str, Any]] = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "tracker" / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "autoescape": True,  # SEC-032: tests/test_no_unsafe_markup.py bans the bypasses
            "context_processors": [
                "django.template.context_processors.request",
                "accounts.context.account_menu",
                "accounts.context.notice",
                "opsmgmt.context.backup_banner",
            ],
        },
    },
]

# Accounts (MOD-004). ``django.contrib.auth`` is not installed: the user model needs only
# ``AbstractBaseUser``, so no permission, group or content-type table exists (SEC-059). The one
# hasher is Argon2id with the ADR-002 parameters; a hash of any other algorithm never verifies.
AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["accounts.backend.TrackerBackend"]
PASSWORD_HASHERS = ["accounts.hashers.TrackerArgon2PasswordHasher"]
# Directory of the two Argon2id slot lock files (SEC-088); empty means the temporary directory.
TRACKER_SLOT_DIR = ""
# The anonymisation ledger (MOD-010, SEC-081): one append-only file on the named volume `ledger`.
TRACKER_LEDGER_PATH = "/ledger/anonymisations.jsonl"

# Attachments (MOD-007, MOD-008, SEC-039, SEC-087). The volume path of the files, the Unix socket
# of the image worker on the volume ``imgsock``, and the directory of the per-user upload lock
# files (empty means the temporary directory, a tmpfs in the container).
TRACKER_ATTACHMENT_ROOT = "/data/attachments"
TRACKER_IMGWORKER_SOCKET = "/imgsock/imgworker.sock"
TRACKER_UPLOAD_LOCK_DIR = ""

# The volume ``backup_status`` as the app mounts it, read-only (API-032, MOD-011): the file
# ``backup.json`` that the backup job writes. ``TRACKER_RESTORE_CHECKS`` switches the detector and
# the ledger reconciliation that the restore gate runs at start-up and every five minutes; the
# production settings never change it, only ``settings_test`` turns it off.
TRACKER_BACKUP_STATUS_PATH = "/backup_status/backup.json"
TRACKER_RESTORE_CHECKS = True

# The volume ``proxy_logs`` as the maintenance container mounts it (``purge_proxy_logs``, MOD-013).
TRACKER_PROXY_LOG_DIR = "/var/log/caddy"

# Time and language (NFR-012: times are stored and shown in UTC, the browser converts).
USE_TZ = True
TIME_ZONE = "UTC"
LANGUAGE_CODE = "en"
USE_I18N = False
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Static files are served by WhiteNoise from STATIC_ROOT (filled by collectstatic at image build).
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
# VD-10 (ZAP 10098): WhiteNoise sends Access-Control-Allow-Origin: * by default; off, so no other
# site can read static files from a script. The app loads them from its own origin.
WHITENOISE_ALLOW_ALL_ORIGINS = False

# Deploy settings behind the proxy so that ``check --deploy --fail-level WARNING`` passes
# (ADR-001, PF-010). Only the proxy can reach the app and it overwrites X-Forwarded-Proto.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = True  # /healthz is answered before this middleware (tracker.wsgi)
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = False
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
# Sessions (MOD-003, DAT-008): server-side rows in tracker_ops.session, 30 minutes idle
# (sliding), 12 hours absolute (AbsoluteTimeoutMiddleware), 15 minutes before login (SD-04).
SESSION_ENGINE = "sessions_app.store"
SESSION_COOKIE_AGE = 1800
SESSION_SAVE_EVERY_REQUEST = True
CSRF_USE_SESSIONS = True  # the CSRF secret lives in the session payload, no CSRF cookie
CSRF_FAILURE_VIEW = "tracker.errors.csrf_failure"
# The one proxy address allowed to set X-Forwarded-For (ADR-013); empty means trust nobody.
TRACKER_PROXY_ADDRESS = ""
SESSION_COOKIE_NAME = "__Host-sessionid"
SESSION_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_PATH = "/"
CSRF_COOKIE_SECURE = True

# Reason for the one silenced check (ADR-001): security.W021 asks for SECURE_HSTS_PRELOAD. The
# public name is not known yet and may be a provider sub-domain that cannot be preloaded.
SILENCED_SYSTEM_CHECKS = ["security.W021"]

# JSON lines on stdout at WARNING and above. The redaction filter drops request bodies, query
# strings, cookies and headers; the formatter escapes control characters (log injection).
# The gunicorn access log is off (src/deploy/gunicorn.conf.py).
LOGGING: dict[str, Any] = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "redact": {"()": "tracker.jsonlog.RedactFilter"},
    },
    "formatters": {
        "json": {"()": "tracker.jsonlog.JsonFormatter"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stdout",
            "level": "WARNING",
            "filters": ["redact"],
            "formatter": "json",
        },
    },
    "root": {"handlers": ["console"], "level": "WARNING"},
    "loggers": {
        "django": {"handlers": ["console"], "level": "WARNING", "propagate": False},
    },
}
