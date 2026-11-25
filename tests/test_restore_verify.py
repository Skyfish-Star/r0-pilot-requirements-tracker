"""Tests of ``restore_verify`` (API-046, SEC-090, SEC-091, SEC-098).

Extra tests that map to no phase 4 TC; the phase 5 case is TC-179. The sets are written by the
real job logic with fake tools (see ``backup_support``), so the manifests, chain and file names
are the ones the job produces. The fake signature is the sha256 of the file.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
from datetime import timedelta
from pathlib import Path

import pytest

from backup_support import START, FakeTools, add_attachment, make_config
from deploy import backup_job as job
from deploy import restore_verify as rv


def fake_verify(path: Path, signature: Path) -> bool:
    return signature.is_file() and signature.read_text("utf-8") == rv.sha256_of(path)


@pytest.fixture
def store(tmp_path: Path) -> Path:
    """Three nights: a full set on day 0 and increments on days 1 and 2."""
    config = make_config(tmp_path)
    tools = FakeTools()
    for day in range(3):
        add_attachment(config)
        job.run_backup(config, tools, START + timedelta(days=day), "scheduled")
    return config.store


def verify(store: Path, label: str = "20260103") -> rv.Plan:
    return rv.verify_set(store, label, fake_verify)


@pytest.mark.tc("TC-179")
def test_a_good_set_passes_and_the_plan_lists_the_chain_base_first(store: Path) -> None:
    plan = verify(store)
    assert [m["label"] for m in plan.manifests] == ["20260101", "20260102", "20260103"]
    assert [p.name for p in plan.attachment_sets] == [
        "att-20260101-full.tar.age",
        "att-20260102-inc.tar.age",
        "att-20260103-inc.tar.age",
    ]
    assert plan.database.name == "db-20260103.sql.gz.age"
    assert plan.counts["items"] == 3


def test_an_earlier_night_restores_with_its_own_shorter_chain(store: Path) -> None:
    plan = verify(store, "20260102")
    assert [m["label"] for m in plan.manifests] == ["20260101", "20260102"]
    assert plan.database.name == "db-20260102.sql.gz.age"


@pytest.mark.tc("TC-179")
def test_an_unsigned_file_is_refused(store: Path) -> None:
    (store / "att-20260102-inc.tar.age.minisig").unlink()
    with pytest.raises(rv.Refused, match="not signed"):
        verify(store)


@pytest.mark.tc("TC-179")
def test_a_file_with_one_flipped_byte_is_refused(store: Path) -> None:
    path = store / "db-20260103.sql.gz.age"
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 0x01
    path.write_bytes(bytes(data))
    with pytest.raises(rv.Refused, match="does not match its manifest"):
        verify(store)


@pytest.mark.tc("TC-179")
def test_an_altered_manifest_is_refused(store: Path) -> None:
    path = store / "manifest-20260102.json"
    path.write_text(path.read_text("utf-8").replace('"items": 3', '"items": 4'), "utf-8")
    with pytest.raises(rv.Refused):
        verify(store)


@pytest.mark.tc("TC-179")
def test_a_manifest_that_is_missing_from_the_chain_is_out_of_sequence(store: Path) -> None:
    (store / "manifest-20260102.json").unlink()
    with pytest.raises(rv.Refused, match="out of sequence"):
        verify(store)


@pytest.mark.tc("TC-179")
def test_a_missing_attachment_set_makes_the_set_incomplete(store: Path) -> None:
    (store / "att-20260102-inc.tar.age").unlink()
    with pytest.raises(rv.Refused, match="incomplete set"):
        verify(store)


def test_a_missing_manifest_for_the_night_is_refused(store: Path) -> None:
    with pytest.raises(rv.Refused, match="no manifest"):
        verify(store, "20260109")


def _key_file(path: Path) -> tuple[Path, str]:
    raw = b"Ed" + bytes(range(8)) + bytes(range(32))
    path.write_text(
        "untrusted comment: minisign public key\n" + base64.b64encode(raw).decode() + "\n",
        encoding="utf-8",
    )
    return path, hashlib.sha256(raw).hexdigest()


def test_the_fingerprint_is_the_sha256_of_the_key_bytes(tmp_path: Path) -> None:
    key, expected = _key_file(tmp_path / "backup.pub")
    assert rv.key_fingerprint(key) == expected
    (tmp_path / "bad.pub").write_text("not a key\n", encoding="utf-8")
    with pytest.raises(rv.Refused):
        rv.key_fingerprint(tmp_path / "bad.pub")


def _arguments(
    store: Path, key: Path, fingerprint: str, record: Path, **extra: str
) -> argparse.Namespace:
    values = {
        "command": "verify",
        "store": store,
        "label": "20260103",
        "public_key": key,
        "expected_fingerprint": fingerprint,
        "record_out": record,
    }
    values.update(extra)
    return argparse.Namespace(**values)


def test_the_record_of_a_verified_set_holds_the_fingerprints_the_sums_and_the_wipe_steps(
    store: Path, tmp_path: Path
) -> None:
    key, fingerprint = _key_file(tmp_path / "backup.pub")
    record = tmp_path / "record.json"

    status = rv.run(_arguments(store, key, fingerprint.upper(), record), fake_verify)

    assert status == 0
    data = json.loads(record.read_text("utf-8"))
    assert data["result"] == "verified"
    assert data["public_key_fingerprint"] == {
        "computed": fingerprint,
        "offline": fingerprint,
        "match": True,
    }
    assert [m["label"] for m in data["manifests"]] == ["20260101", "20260102", "20260103"]
    assert data["wipe_steps"] == list(rv.WIPE_STEPS)
    assert any(f["name"] == "db-20260103.sql.gz.age" for f in data["files"])


def test_a_wrong_fingerprint_is_refused_and_recorded_before_any_file_is_read(
    store: Path, tmp_path: Path
) -> None:
    key, _ = _key_file(tmp_path / "backup.pub")
    record = tmp_path / "record.json"

    status = rv.run(_arguments(store, key, "00" * 32, record), fake_verify)

    assert status == 1
    data = json.loads(record.read_text("utf-8"))
    assert data["result"] == "refused"
    assert "fingerprint" in data["refusal"]
    assert data["public_key_fingerprint"]["match"] is False
    assert data["files"] == []


@pytest.mark.tc("TC-179")
def test_a_refused_restore_starts_no_sink(
    store: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, fingerprint = _key_file(tmp_path / "backup.pub")
    (store / "db-20260103.sql.gz.age.minisig").unlink()
    started: list[str] = []
    monkeypatch.setattr(rv, "stream_decrypted", lambda *a, **k: started.append("sink"))
    arguments = _arguments(
        store,
        key,
        fingerprint,
        tmp_path / "record.json",
        command="restore",
        age_identity=tmp_path / "identity.txt",
        db_sink="true",
        att_sink="true",
        ledger_sink="",
    )

    assert rv.run(arguments, fake_verify) == 1
    assert started == []


def test_a_verified_restore_streams_the_database_then_the_sets_base_first(
    store: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, fingerprint = _key_file(tmp_path / "backup.pub")
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        rv,
        "stream_decrypted",
        lambda encrypted, identity, sink, *, gunzip: calls.append((encrypted.name, sink)),
    )
    arguments = _arguments(
        store,
        key,
        fingerprint,
        tmp_path / "record.json",
        command="restore",
        age_identity=tmp_path / "identity.txt",
        db_sink="db-sink",
        att_sink="att-sink",
        ledger_sink="ledger-sink",
    )

    assert rv.run(arguments, fake_verify) == 0
    assert calls == [
        ("db-20260103.sql.gz.age", "db-sink"),
        ("att-20260101-full.tar.age", "att-sink"),
        ("att-20260102-inc.tar.age", "att-sink"),
        ("att-20260103-inc.tar.age", "att-sink"),
    ]
    assert json.loads((tmp_path / "record.json").read_text("utf-8"))["result"] == "restored"
