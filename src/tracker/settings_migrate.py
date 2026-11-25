"""Settings of the one-shot ``migrate`` service (MOD-015, ADR-005, ADR-007).

The service holds one secret only, ``db_migrate_password`` (ADR-007: "no secret is mounted in
``migrate`` other than ``db_migrate_password``"). The app settings need the Django secret key and
the encryption keys, so ``migrate`` runs with this module instead. It connects as the ``migrate``
account, the only account with DDL rights (ADR-005). The secret key is generated at each start: a
migration signs nothing, so it never has to equal the key of the app, and no key is read. The
module also serves ``collectstatic`` at image build time, which does not connect to the database.
"""

from __future__ import annotations

import os
import secrets

from tracker.dbconfig import app_database
from tracker.secretfile import read_secret
from tracker.settings_base import *  # noqa: F403

SECRET_KEY = secrets.token_urlsafe(64)
ALLOWED_HOSTS: list[str] = []

DATABASES = {
    "default": app_database(
        user="migrate",
        password=read_secret("DB_MIGRATE_PASSWORD_FILE"),
        host=os.environ.get("DB_HOST", "db"),
        port=os.environ.get("DB_PORT", "3306"),
    ),
}
