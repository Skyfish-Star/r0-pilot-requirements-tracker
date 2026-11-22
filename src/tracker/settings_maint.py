"""Settings of the maintenance container (MOD-013, SEC-095).

No ``SECRET_KEY``, no application secret, no ``app`` database account and no rights on the
``tracker`` schema. The ``maint`` account works on ``tracker_ops`` and the ``audit_retention``
account on ``tracker_audit`` (ADR-005). Only the commands of MOD-013 use this module.
"""

from __future__ import annotations

import os

from tracker.dbconfig import maintenance_database
from tracker.secretfile import read_secret

DEBUG = False
INSTALLED_APPS: list[str] = []
USE_TZ = True
TIME_ZONE = "UTC"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

_host = os.environ.get("DB_HOST", "db")
_port = os.environ.get("DB_PORT", "3306")

DATABASES = {
    "default": maintenance_database(
        user="maint",
        password=read_secret("DB_MAINT_PASSWORD_FILE"),
        host=_host,
        port=_port,
        name="tracker_ops",
    ),
    "audit": maintenance_database(
        user="audit_retention",
        password=read_secret("DB_AUDIT_RETENTION_PASSWORD_FILE"),
        host=_host,
        port=_port,
        name="tracker_audit",
    ),
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"redact": {"()": "tracker.jsonlog.RedactFilter"}},
    "formatters": {"json": {"()": "tracker.jsonlog.JsonFormatter"}},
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
}
