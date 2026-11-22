"""Smoke tests of the settings split: secrets from *_FILE, deploy checks, maintenance settings.

Extra tests that map to no TC. Each runs Django in a child process so the settings module of
the test run stays untouched. All secret values are generated.
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "src"


def _run(module: str, code: str, env_extra: dict[str, str], args: list[str] | None = None):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DJANGO_", "DB_", "TRACKER_"))}
    env.update(env_extra)
    env["DJANGO_SETTINGS_MODULE"] = module
    env["PYTHONPATH"] = str(SRC)
    command = [sys.executable, *(args or ["-c", code])]
    return subprocess.run(  # noqa: S603
        command, cwd=SRC, env=env, capture_output=True, text=True, timeout=120, check=False
    )


@pytest.fixture
def app_secrets(tmp_path: Path) -> dict[str, str]:
    key = tmp_path / "django_secret_key"
    key.write_text(secrets.token_urlsafe(64) + "\n", encoding="utf-8")
    password = tmp_path / "db_app_password"
    password.write_text(secrets.token_urlsafe(24) + "\n", encoding="utf-8")
    return {
        "DJANGO_SECRET_KEY_FILE": str(key),
        "DB_APP_PASSWORD_FILE": str(password),
        "TRACKER_PUBLIC_HOST": "tracker.example.invalid",
    }


def test_app_settings_read_secrets_from_files(app_secrets: dict[str, str]) -> None:
    code = (
        "import json, pathlib, os\n"
        "from django.conf import settings\n"
        "db = settings.DATABASES['default']\n"
        "key = pathlib.Path(os.environ['DJANGO_SECRET_KEY_FILE']).read_text().rstrip('\\n')\n"
        "pw = pathlib.Path(os.environ['DB_APP_PASSWORD_FILE']).read_text().rstrip('\\n')\n"
        "print(json.dumps({'key': settings.SECRET_KEY == key, 'pw': db['PASSWORD'] == pw,\n"
        "  'iso': db['OPTIONS']['isolation_level'], 'atomic': db['ATOMIC_REQUESTS'],\n"
        "  'hosts': settings.ALLOWED_HOSTS, 'debug': settings.DEBUG}))\n"
    )
    result = _run("tracker.settings", code, app_secrets)
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)
    assert out == {
        "key": True,
        "pw": True,
        "iso": "read committed",
        "atomic": True,
        "hosts": ["tracker.example.invalid"],
        "debug": False,
    }


def test_app_settings_refuse_to_start_without_a_secret_file(app_secrets: dict[str, str]) -> None:
    del app_secrets["DJANGO_SECRET_KEY_FILE"]
    result = _run("tracker.settings", "import django.conf as c; c.settings.SECRET_KEY", app_secrets)
    assert result.returncode != 0
    assert "DJANGO_SECRET_KEY_FILE is not set" in result.stderr


def test_check_deploy_passes_at_warning_level(app_secrets: dict[str, str]) -> None:
    result = _run(
        "tracker.settings",
        "",
        app_secrets,
        ["manage.py", "check", "--deploy", "--fail-level", "WARNING"],
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_maintenance_settings_hold_no_secret_key_and_no_app_account(tmp_path: Path) -> None:
    maint = tmp_path / "maint"
    maint.write_text(secrets.token_urlsafe(24), encoding="utf-8")
    retention = tmp_path / "retention"
    retention.write_text(secrets.token_urlsafe(24), encoding="utf-8")
    env = {
        "DB_MAINT_PASSWORD_FILE": str(maint),
        "DB_AUDIT_RETENTION_PASSWORD_FILE": str(retention),
    }
    code = (
        "import json\n"
        "from django.conf import settings\n"
        "users = sorted(d['USER'] for d in settings.DATABASES.values())\n"
        "from django.core.exceptions import ImproperlyConfigured\n"
        "try:\n"
        "    settings.SECRET_KEY\n"
        "    has_key = True\n"
        "except ImproperlyConfigured:\n"
        "    has_key = False\n"
        "print(json.dumps({'users': users, 'key': has_key}))\n"
    )
    result = _run("tracker.settings_maint", code, env)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"users": ["audit_retention", "maint"], "key": False}
