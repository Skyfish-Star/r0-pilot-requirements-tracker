"""Settings for the tests: the app settings with generated values and a test database.

No secret is stored here. The secret key is generated at every start. The database password
comes from ``TEST_DB_PASSWORD``, which the CI workflow sets to a throw-away value for its
service container; tests that need no database never connect.
"""

from __future__ import annotations

import os
import secrets

from cryptography.fernet import Fernet

from tracker.dbconfig import app_database
from tracker.settings_base import *  # noqa: F403
from tracker.settings_base import BASE_DIR

# The maintenance commands run in their own container with ``settings_maint``; the tests call
# them on the one test connection (or on accounts with the maintenance grants, see the tests).
INSTALLED_APPS = [*INSTALLED_APPS, "maintenance"]  # noqa: F405
SECRET_KEY = secrets.token_urlsafe(64)
# Generated at every start, like the secret key (no key in the repository).
TRACKER_ENCRYPTION_KEYS = (Fernet.generate_key().decode(),)
TRACKER_RECOVERY_KEYS = (secrets.token_urlsafe(32),)
ALLOWED_HOSTS = ["testserver"]
# The restore gate still reads ``ops_state`` on every request, but the detector and the ledger
# reconciliation it would run at the first request and every five minutes are off: the tests that
# cover them call them directly (or switch this on with the clock under their control), so one
# test cannot close the gate for the next.
TRACKER_RESTORE_CHECKS = False
# Serve the app's own static folder directly; no collectstatic step is needed in tests.
STATIC_ROOT = BASE_DIR / "static_client" / "static"

DATABASES = {
    "default": app_database(
        user=os.environ.get("TEST_DB_USER", "root"),
        password=os.environ.get("TEST_DB_PASSWORD", ""),
        host=os.environ.get("TEST_DB_HOST", "127.0.0.1"),
        port=os.environ.get("TEST_DB_PORT", "3306"),
    ),
}
