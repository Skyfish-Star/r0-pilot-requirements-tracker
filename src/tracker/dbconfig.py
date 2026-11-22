"""Database connection settings (MOD-001, DAT-013, ADR-005).

The ``app`` connection runs every view in one transaction (``ATOMIC_REQUESTS``) at isolation
level READ COMMITTED. MariaDB's default REPEATABLE READ would give a snapshot at the first read,
so a count or maximum read after a ``FOR UPDATE`` lock could see old data (DC-015). Under READ
COMMITTED each statement sees the latest committed rows.

If binary logging is ever enabled on the server, ``binlog_format`` must be ROW or MIXED, which
READ COMMITTED requires (data design issue 14(d)). The migrate and maintenance accounts are not
affected by this option because they do not use this connection.
"""

from __future__ import annotations

from typing import Any

ISOLATION_LEVEL = "read committed"


def app_database(
    *,
    user: str,
    password: str,
    host: str,
    port: str,
    name: str = "tracker",
) -> dict[str, Any]:
    """Return the Django ``DATABASES["default"]`` entry of the one app connection."""
    return {
        "ENGINE": "django.db.backends.mysql",
        "NAME": name,
        "USER": user,
        "PASSWORD": password,
        "HOST": host,
        "PORT": port,
        "ATOMIC_REQUESTS": True,
        "CONN_MAX_AGE": 0,
        "OPTIONS": {
            "charset": "utf8mb4",
            "isolation_level": ISOLATION_LEVEL,
        },
    }


def maintenance_database(
    *,
    user: str,
    password: str,
    host: str,
    port: str,
    name: str,
) -> dict[str, Any]:
    """Return a connection entry for the maintenance container (``settings_maint``, MOD-013).

    No ``ATOMIC_REQUESTS`` (the container serves no requests) and no app account.
    """
    return {
        "ENGINE": "django.db.backends.mysql",
        "NAME": name,
        "USER": user,
        "PASSWORD": password,
        "HOST": host,
        "PORT": port,
        "ATOMIC_REQUESTS": False,
        "CONN_MAX_AGE": 0,
        "OPTIONS": {"charset": "utf8mb4"},
    }
