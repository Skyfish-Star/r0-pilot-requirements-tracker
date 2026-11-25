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
from cryptography.fernet import Fernet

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
    encryption = tmp_path / "app_encryption_key"
    encryption.write_text(Fernet.generate_key().decode() + "\n", encoding="utf-8")
    recovery = tmp_path / "recovery_code_key"
    recovery.write_text(secrets.token_urlsafe(32) + "\n", encoding="utf-8")
    return {
        "DJANGO_SECRET_KEY_FILE": str(key),
        "DB_APP_PASSWORD_FILE": str(password),
        "APP_ENCRYPTION_KEY_FILE": str(encryption),
        "RECOVERY_CODE_KEY_FILE": str(recovery),
        "TRACKER_PUBLIC_HOST": "tracker.example.invalid",
        "TRACKER_PROXY_ADDRESS": "10.231.10.10",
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


def test_app_settings_keep_the_valid_proxy_address(app_secrets: dict[str, str]) -> None:
    code = "from django.conf import settings; print(settings.TRACKER_PROXY_ADDRESS)"
    result = _run("tracker.settings", code, app_secrets)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "10.231.10.10"


@pytest.mark.parametrize("value", [None, "", "   ", "proxy", "10.231.10", "10.231.10.10/24"])
def test_app_settings_refuse_to_start_without_a_valid_proxy_address(
    app_secrets: dict[str, str], value: str | None
) -> None:
    """SR-005, SEC-005, SEC-067: an empty or invalid proxy address stops the start."""
    if value is None:
        del app_secrets["TRACKER_PROXY_ADDRESS"]
    else:
        app_secrets["TRACKER_PROXY_ADDRESS"] = value
    result = _run("tracker.settings", "import django.conf as c; c.settings.SECRET_KEY", app_secrets)
    assert result.returncode != 0
    assert "ImproperlyConfigured" in result.stderr
    assert "TRACKER_PROXY_ADDRESS is not" in result.stderr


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


def test_app_settings_read_the_encryption_and_recovery_keys_from_files(
    app_secrets: dict[str, str], tmp_path: Path
) -> None:
    previous = tmp_path / "previous_encryption_key"
    previous.write_text(Fernet.generate_key().decode(), encoding="utf-8")
    code = (
        "import json, pathlib, os\n"
        "from django.conf import settings\n"
        "read = lambda name: pathlib.Path(os.environ[name]).read_text().strip()\n"
        "print(json.dumps({\n"
        "  'enc': list(settings.TRACKER_ENCRYPTION_KEYS) == [read('APP_ENCRYPTION_KEY_FILE'),\n"
        "    read('APP_ENCRYPTION_KEY_PREVIOUS_FILE')],\n"
        "  'rec': list(settings.TRACKER_RECOVERY_KEYS) == [read('RECOVERY_CODE_KEY_FILE')]}))\n"
    )
    env = {**app_secrets, "APP_ENCRYPTION_KEY_PREVIOUS_FILE": str(previous)}
    result = _run("tracker.settings", code, env)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"enc": True, "rec": True}


@pytest.mark.parametrize("name", ["APP_ENCRYPTION_KEY_FILE", "RECOVERY_CODE_KEY_FILE"])
def test_app_settings_refuse_to_start_without_a_key_file(
    app_secrets: dict[str, str], name: str
) -> None:
    del app_secrets[name]
    result = _run("tracker.settings", "import django.conf as c; c.settings.SECRET_KEY", app_secrets)
    assert result.returncode != 0
    assert f"{name} is not set" in result.stderr


def test_a_previous_key_file_that_cannot_be_read_stops_the_start(
    app_secrets: dict[str, str], tmp_path: Path
) -> None:
    env = {**app_secrets, "RECOVERY_CODE_KEY_PREVIOUS_FILE": str(tmp_path / "missing")}
    result = _run("tracker.settings", "import django.conf as c; c.settings.SECRET_KEY", env)
    assert result.returncode != 0
    assert "RECOVERY_CODE_KEY_PREVIOUS_FILE names a file that cannot be read" in result.stderr
