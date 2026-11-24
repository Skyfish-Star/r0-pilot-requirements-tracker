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
# The one app with no models: it only carries the maintenance commands, so ``manage.py`` finds them.
INSTALLED_APPS: list[str] = ["maintenance"]
USE_TZ = True
TIME_ZONE = "UTC"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Which connection each job uses (``maintenance.jobs``): ``maint`` on ``tracker_ops`` is the
# default, ``audit_retention`` on ``tracker_audit`` is ``audit``.
TRACKER_MAINT_OPS_ALIAS = "default"
TRACKER_MAINT_AUDIT_ALIAS = "audit"
# The volumes the jobs delete from (ADR-011): attachments and the rolled proxy logs.
TRACKER_ATTACHMENT_ROOT = os.environ.get("TRACKER_ATTACHMENT_ROOT", "/data/attachments")
TRACKER_PROXY_LOG_DIR = os.environ.get("TRACKER_PROXY_LOG_DIR", "/var/log/caddy")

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
