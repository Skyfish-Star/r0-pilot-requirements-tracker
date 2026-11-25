"""Helpers of the backup job tests: fake tools, a configuration on a temporary folder (MOD-012).

The fake "encryption" keeps the bytes and the fake "signature" is the sha256 of the file, so a
changed file fails verification like it would with minisign.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import IO

from deploy import backup_job as job

START = datetime(2026, 1, 1, 1, 30, tzinfo=UTC)


class FakeTools:
    def __init__(self) -> None:
        self.dump_calls = 0
        self.fail_dump = False
        self.rows = {"items": 3, "attachment_rows": 2, "accounts": 2}

    def dump(self) -> Iterator[bytes]:
        self.dump_calls += 1
        yield b"-- dump of tracker\n"
        if self.fail_dump:
            raise job.BackupError("the database dump failed: access denied")
        yield b"INSERT INTO item VALUES (1);\n"

    @contextmanager
    def open_encrypted(self, target: Path) -> Iterator[IO[bytes]]:
        part = target.with_name(target.name + ".part")
        with part.open("wb") as handle:
            yield handle
        os.replace(part, target)

    def sign(self, path: Path, signature: Path) -> None:
        signature.write_text(job.sha256_of(path), encoding="utf-8")

    def verify(self, path: Path, signature: Path) -> bool:
        return signature.is_file() and signature.read_text("utf-8") == job.sha256_of(path)

    def counts(self) -> dict[str, int]:
        return dict(self.rows)


def make_config(tmp_path: Path, quota: int = 50 * job.GB) -> job.Config:
    for name in ("store", "status", "attachments", "ledger"):
        (tmp_path / name).mkdir(exist_ok=True)
    return job.Config(
        store=tmp_path / "store",
        status_file=tmp_path / "status" / "backup.json",
        attachment_root=tmp_path / "attachments",
        ledger_file=tmp_path / "ledger" / "anonymisations.jsonl",
        quota_bytes=quota,
        secrets_dir=tmp_path / "secrets",
        db_host="db",
        db_port="3306",
        lock_file=tmp_path / "backup.lock",
    )


def add_attachment(config: job.Config, content: bytes = b"\x89PNG-test") -> str:
    token = str(uuid.uuid4())
    directory = config.attachment_root / token[:2]
    directory.mkdir(exist_ok=True)
    (directory / f"{token}.png").write_bytes(content)
    return f"{token[:2]}/{token}.png"
