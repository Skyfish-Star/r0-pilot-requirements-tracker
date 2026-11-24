"""The anonymisation ledger and the guard of ``anonymise`` (MOD-010, SEC-081). No database.

They map to no TC (the ledger is checked through the anonymise cases TC-048 and TC-241, which
need MariaDB). They run locally. Every value is generated.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from accounts.models import User
from privacy import anonymise, ledger
from tracker import settings_base


@pytest.fixture
def ledger_file(settings: Any, tmp_path: Path) -> Path:
    path = tmp_path / "anonymisations.jsonl"
    settings.TRACKER_LEDGER_PATH = str(path)
    return path


def test_the_default_ledger_path_is_the_file_on_the_ledger_volume() -> None:
    assert settings_base.TRACKER_LEDGER_PATH == "/ledger/anonymisations.jsonl"


def test_append_writes_one_json_line_with_the_id_and_a_utc_time(ledger_file: Path) -> None:
    ledger.append(41, datetime(2026, 11, 24, 10, 30, 5, tzinfo=UTC))
    assert ledger_file.read_text(encoding="utf-8") == (
        '{"user_id": 41, "date": "2026-11-24T10:30:05Z"}\n'
    )
    assert json.loads(ledger_file.read_text(encoding="utf-8")) == {
        "user_id": 41,
        "date": "2026-11-24T10:30:05Z",
    }


def test_lines_are_only_appended_and_read_back_in_order(ledger_file: Path) -> None:
    for user_id in (3, 1, 2):
        ledger.append(user_id)
    assert [uid for uid, _ in ledger.read_all()] == [3, 1, 2]
    first = ledger_file.read_text(encoding="utf-8")
    ledger.append(9)
    assert ledger_file.read_text(encoding="utf-8").startswith(first)


def test_a_missing_ledger_reads_as_empty(ledger_file: Path) -> None:
    assert not ledger_file.exists()
    assert ledger.read_all() == []


@pytest.mark.parametrize(
    "line",
    [
        "not json",
        "[1, 2]",
        '{"user_id": "7", "date": "x"}',
        '{"user_id": true, "date": "x"}',
        '{"user_id": 7}',
        '{"date": "x"}',
    ],
)
def test_a_damaged_ledger_line_is_reported_not_skipped(ledger_file: Path, line: str) -> None:
    ledger.append(1)
    with ledger_file.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
    with pytest.raises(ValueError, match="ledger line 2"):
        ledger.read_all()


def test_blank_lines_are_ignored(ledger_file: Path) -> None:
    ledger_file.write_text('\n{"user_id": 5, "date": "d"}\n\n', encoding="utf-8")
    assert ledger.read_all() == [(5, "d")]


def test_an_unwritable_ledger_directory_raises_os_error(settings: Any, tmp_path: Path) -> None:
    settings.TRACKER_LEDGER_PATH = str(tmp_path / "missing" / "anonymisations.jsonl")
    with pytest.raises(OSError):
        ledger.append(1)


def test_anonymise_refuses_an_enabled_or_an_already_anonymised_account() -> None:
    enabled = User(id=5, login_name="someone", display_name="Some One", role="Reporter")
    already = User(
        id=6,
        login_name="Anonymised user 6",
        display_name="Anonymised user 6",
        role="Reporter",
        is_enabled=False,
        anonymised=True,
    )
    for account in (enabled, already):
        with pytest.raises(ValueError, match="only a disabled account"):
            anonymise(account, "operator")
