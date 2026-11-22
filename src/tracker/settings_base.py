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
]

# Order matters. The header middleware is outermost so that every response, including the
# 400 for a bad Host and the static files of WhiteNoise, carries the fixed headers (API-002).
# Sessions, CSRF, rate counters, authentication and the deny-by-default policy are added by
# INC-02 and later, the restore gate by INC-13.
MIDDLEWARE = [
    "tracker.middleware.SecurityHeadersMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "tracker.middleware.ConflictMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "tracker.urls"
WSGI_APPLICATION = "tracker.wsgi.application"

TEMPLATES: list[dict[str, Any]] = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "tracker" / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "autoescape": True,  # mark_safe and |safe are banned by a semgrep rule (SEC-032)
            "context_processors": [
                "django.template.context_processors.request",
            ],
        },
    },
]

# Time and language (NFR-012: times are stored and shown in UTC, the browser converts).
USE_TZ = True
TIME_ZONE = "UTC"
LANGUAGE_CODE = "en"
USE_I18N = False
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Static files are served by WhiteNoise from STATIC_ROOT (filled by collectstatic at image build).
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Deploy settings behind the proxy so that ``check --deploy --fail-level WARNING`` passes
# (ADR-001, PF-010). Only the proxy can reach the app and it overwrites X-Forwarded-Proto.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = True  # /healthz is answered before this middleware (tracker.wsgi)
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = False
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "no-referrer"
X_FRAME_OPTIONS = "DENY"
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
