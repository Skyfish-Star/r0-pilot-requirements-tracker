"""D-04: the row counts of the backup job, with a fake MariaDB client (MOD-012, API-042)."""

from __future__ import annotations

import secrets
import subprocess
from pathlib import Path
from typing import Any

import pytest

from backup_support import make_config
from deploy import backup_job as job

# Generated per run: tests never carry a fixed password, even a fake one (gitleaks).
PASSWORD = secrets.token_urlsafe(18)
CLIENT_ERROR = (
    "--------------\n"
    "SELECT (SELECT COUNT(*) FROM tracker.item)\n"
    "--------------\n\n"
    "ERROR 1146 (42S02) at line 1: Table 'tracker.item' doesn't exist\n"
)


def tools_with_fake_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, result: Any) -> Any:
    config = make_config(tmp_path)
    config.secrets_dir.mkdir()
    (config.secrets_dir / "db_backup_password").write_text(PASSWORD + "\n", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    seen: list[list[str]] = []

    def fake(command: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
        seen.append(command)
        return result

    monkeypatch.setattr(job, "run_tool", fake)
    tools = job.RealTools(config, work)
    tools.seen = seen  # type: ignore[attr-defined]
    return tools


@pytest.mark.tc("TC-188")
def test_the_counts_parse_and_the_password_stays_off_the_command_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    done = subprocess.CompletedProcess([], 0, stdout=b"3\t2\t5\n", stderr=b"")
    tools = tools_with_fake_client(tmp_path, monkeypatch, done)
    assert tools.counts() == {"items": 3, "attachment_rows": 2, "accounts": 5}
    command = tools.seen[0]
    assert command[0] == "mariadb"
    assert not any(PASSWORD in part for part in command)
    assert any(part.startswith("--defaults-extra-file=") for part in command)
    tools.close()


@pytest.mark.tc("TC-188")
def test_a_failed_count_shows_the_clients_error_and_no_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    failed = subprocess.CompletedProcess(
        [], 1, stdout=b"", stderr=(CLIENT_ERROR + f"connect as {PASSWORD}\n").encode()
    )
    tools = tools_with_fake_client(tmp_path, monkeypatch, failed)
    with pytest.raises(job.BackupError) as raised:
        tools.counts()
    message = str(raised.value)
    assert "ERROR 1146" in message
    assert "doesn't exist" in message
    assert PASSWORD not in message
    assert not message.startswith("the row counts could not be read: ---")
    tools.close()


def test_client_error_drops_dash_lines_replaces_secrets_and_is_cut() -> None:
    assert job.client_error(b"--------------\n\n") == "no message"
    assert job.client_error(b"", []) == "no message"
    assert job.client_error(b"oops s3cret here", ["s3cret"]) == "oops *** here"
    assert len(job.client_error(b"ERROR " + b"x" * 1000)) == 400
