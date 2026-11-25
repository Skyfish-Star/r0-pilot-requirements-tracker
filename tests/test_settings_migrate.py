"""The settings of the migrate service need one secret only (MOD-015, ADR-005, ADR-007).

Extra tests that map to no TC. Each runs Django in a child process, so the settings module of the
test run stays untouched. The password is generated.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"


def _run(env_extra: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DJANGO_", "DB_", "TRACKER_"))}
    env.update({"DJANGO_SETTINGS_MODULE": "tracker.settings_migrate", "PYTHONPATH": str(SRC)})
    env.update(env_extra)
    return subprocess.run(  # noqa: S603
        [sys.executable, *args],
        cwd=SRC,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_the_migrate_settings_use_the_migrate_account_and_read_no_other_secret(
    tmp_path: Path,
) -> None:
    password = tmp_path / "db_migrate_password"
    password.write_text(secrets.token_hex(32) + "\n", encoding="utf-8")
    code = (
        "import django; django.setup(); from django.conf import settings as s; "
        "d = s.DATABASES['default']; "
        "print(d['USER'], d['NAME'], d['HOST'], len(s.SECRET_KEY) > 40, "
        "hasattr(s, 'TRACKER_ENCRYPTION_KEYS'), d['PASSWORD'] == open(r'"
        + str(password)
        + "').read().strip())"
    )
    done = _run({"DB_MIGRATE_PASSWORD_FILE": str(password)}, "-c", code)
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["migrate", "tracker", "db", "True", "False", "True"]


def test_the_system_check_passes_with_only_the_migrate_password(tmp_path: Path) -> None:
    password = tmp_path / "db_migrate_password"
    password.write_text(secrets.token_hex(32) + "\n", encoding="utf-8")
    done = _run({"DB_MIGRATE_PASSWORD_FILE": str(password)}, "manage.py", "check")
    assert done.returncode == 0, done.stderr


def test_a_missing_password_file_stops_the_start_with_a_message_that_names_the_variable() -> None:
    done = _run({}, "-c", "import django; django.setup()")
    assert done.returncode != 0
    assert "DB_MIGRATE_PASSWORD_FILE is not set" in done.stderr
