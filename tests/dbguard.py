"""Fail-closed guard for the test fixture that drops and creates the fixed schemas.

``tracker_ops`` and ``tracker_audit`` are the production schema names, so the fixture in
``conftest.py`` must never run against a server by accident. It runs only when
``TRACKER_TEST_DB_RESET=1`` is set explicitly (the CI workflow sets it for the test step only).
Without it the fixture refuses, whatever the host is. The host check is a second message for
the common mistake: a non-local ``TEST_DB_HOST`` is named in the refusal.
"""

from __future__ import annotations

from collections.abc import Mapping

OPT_IN = "TRACKER_TEST_DB_RESET"
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})


def check_reset_allowed(env: Mapping[str, str]) -> None:
    """Raise ``RuntimeError`` unless dropping the fixed schemas is explicitly allowed."""
    if env.get(OPT_IN) == "1":
        return
    host = env.get("TEST_DB_HOST", "127.0.0.1")
    where = "" if host in LOCAL_HOSTS else f" (TEST_DB_HOST={host!r} is not a local host)"
    raise RuntimeError(
        f"Refusing to drop and create the schemas tracker_ops and tracker_audit{where}. "
        f"They are the production schema names. Set {OPT_IN}=1 only for a throw-away "
        "test database."
    )
