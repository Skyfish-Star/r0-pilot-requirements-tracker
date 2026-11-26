"""Tests of the backup job logic (MOD-012, API-042, ADR-009).

Extra tests that map to no phase 4 TC: the job's decisions and file layout are proved here with
fake tools (no database, no age, no minisign), so they run in every pytest job. The real tools
only run in the backup image; the phase 5 cases that exercise them are TC-175 (retention), TC-226
(space check) and TC-179 (restore_verify). The fake "encryption" keeps the bytes and the fake
"signature" is the sha256 of the file, which is enough to show that a changed file fails.
"""

from __future__ import annotations

import gzip
import io
import json
import tarfile
import uuid
from datetime import timedelta
from pathlib import Path

import pytest

from backup_support import START, FakeTools, add_attachment, make_config
from deploy import backup_job as job


def tar_names(path: Path) -> list[str]:
    with tarfile.open(fileobj=io.BytesIO(path.read_bytes()), mode="r:") as archive:
        return sorted(archive.getnames())


def manifest_of(config: job.Config, label: str) -> dict:
    return json.loads((config.store / f"manifest-{label}.json").read_text("utf-8"))


@pytest.mark.tc("TC-226")
def test_the_space_check_accepts_exactly_the_remaining_space_and_refuses_one_byte_more() -> None:
    job.check_space(50 * job.GB, 50 * job.GB, 0, 10**15)  # fits exactly
    with pytest.raises(job.BackupError, match="not enough space"):
        job.check_space(50 * job.GB + 1, 50 * job.GB, 0, 10**15)
    with pytest.raises(job.BackupError):  # the free space of the file system counts too
        job.check_space(10, 50 * job.GB, 0, 9)
    with pytest.raises(job.BackupError):  # what the store already holds counts against the quota
        job.check_space(10, 100, 95, 10**15)


def test_an_incremental_night_needs_3_gb_and_a_full_night_adds_the_attachment_total() -> None:
    assert job.space_needed(full=False, attachment_total=7 * job.GB) == 3 * job.GB
    assert job.space_needed(full=True, attachment_total=7 * job.GB) == 10 * job.GB


def test_the_first_run_writes_a_full_set_and_the_manifest_last(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    name = add_attachment(config)
    config.ledger_file.write_text('{"user_id": 4, "date": "2026-01-01"}\n', encoding="utf-8")
    tools = FakeTools()

    outcome = job.run_backup(config, tools, START, "scheduled")

    store = config.store
    assert sorted(p.name for p in store.iterdir()) == sorted(
        [
            "db-20260101.sql.gz.age",
            "db-20260101.sql.gz.age.minisig",
            "att-20260101-full.tar.age",
            "att-20260101-full.tar.age.minisig",
            "ledger-20260101.jsonl.age",
            "ledger-20260101.jsonl.age.minisig",
            "catalog-20260101.json",
            "catalog-20260101.json.minisig",
            "manifest-20260101.json",
            "manifest-20260101.json.minisig",
        ]
    )
    manifest = manifest_of(config, "20260101")
    assert (manifest["sequence"], manifest["kind"], manifest["chain_base"]) == (
        1,
        "full",
        "20260101",
    )
    assert manifest["previous_manifest_sha256"] is None
    assert manifest["counts"] == {
        "items": 3,
        "attachment_rows": 2,
        "accounts": 2,
        "attachment_files": 1,
    }
    for entry in manifest["files"]:  # every listed file is there with the recorded sum
        assert job.sha256_of(store / entry["name"]) == entry["sha256"]
        assert (
            job.sha256_of(store / entry["name"])
            == (store / (entry["name"] + ".minisig")).read_text()
        )
    assert tar_names(store / "att-20260101-full.tar.age") == [name]
    dump = gzip.decompress((store / "db-20260101.sql.gz.age").read_bytes())
    assert dump.startswith(b"-- dump of tracker")
    assert outcome["manifest_sha256"] == job.sha256_of(store / "manifest-20260101.json")
    assert not list(store.glob("*.part"))


def test_the_next_night_is_incremental_and_chains_to_the_previous_manifest(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    add_attachment(config)
    tools = FakeTools()
    job.run_backup(config, tools, START, "scheduled")
    new_name = add_attachment(config)

    job.run_backup(config, tools, START + timedelta(days=1), "scheduled")

    second = manifest_of(config, "20260102")
    assert (second["sequence"], second["kind"], second["chain_base"]) == (
        2,
        "incremental",
        "20260101",
    )
    assert second["previous_manifest_sha256"] == job.sha256_of(
        config.store / "manifest-20260101.json"
    )
    assert tar_names(config.store / "att-20260102-inc.tar.age") == [new_name]


def test_a_new_full_set_starts_when_the_chain_base_is_30_days_old(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    add_attachment(config)
    tools = FakeTools()
    for day in (0, 1, 29, 30):
        job.run_backup(config, tools, START + timedelta(days=day), "scheduled")
    kinds = {m["label"]: m["kind"] for _, m in job.load_manifests(config.store)}
    assert kinds == {
        "20260101": "full",
        "20260102": "incremental",
        "20260130": "incremental",
        "20260131": "full",
    }
    assert manifest_of(config, "20260131")["chain_base"] == "20260131"
    assert manifest_of(config, "20260131")["sequence"] == 4


def test_a_second_run_on_the_same_day_gets_its_own_label(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    tools = FakeTools()
    job.run_backup(config, tools, START, "scheduled")
    job.run_backup(config, tools, START + timedelta(hours=2), "on-demand")
    assert (config.store / "manifest-20260101-2.json").is_file()
    assert manifest_of(config, "20260101-2")["trigger"] == "on-demand"


def test_files_without_a_manifest_and_part_files_are_removed_at_the_next_run(
    tmp_path: Path,
) -> None:
    config = make_config(tmp_path)
    tools = FakeTools()
    job.run_backup(config, tools, START, "scheduled")
    for stray in (
        "db-20260102.sql.gz.age",
        "db-20260102.sql.gz.age.minisig",
        "att-20260102-inc.tar.age.part",
        "manifest-20260102.json.part",
    ):
        (config.store / stray).write_bytes(b"x")
    (config.store / "notes.txt").write_text("not ours", encoding="utf-8")

    job.run_backup(config, tools, START + timedelta(days=1), "scheduled")

    names = {p.name for p in config.store.iterdir()}
    assert "notes.txt" in names  # a file that is not part of a set is left alone
    assert "att-20260102-inc.tar.age.part" not in names
    assert "manifest-20260102.json.part" not in names
    assert "db-20260102.sql.gz.age" in names  # the new night wrote its own file of that name
    assert (config.store / "manifest-20260102.json").is_file()


def test_a_changed_latest_manifest_stops_the_run_before_anything_is_written(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    tools = FakeTools()
    job.run_backup(config, tools, START, "scheduled")
    path = config.store / "manifest-20260101.json"
    path.write_text(path.read_text("utf-8").replace('"sequence": 1', '"sequence": 1 '), "utf-8")
    before = sorted(p.name for p in config.store.iterdir())

    with pytest.raises(job.BackupError, match="does not verify"):
        job.run_backup(config, tools, START + timedelta(days=1), "scheduled")
    assert sorted(p.name for p in config.store.iterdir()) == before


@pytest.mark.tc("TC-175")
def test_retention_keeps_29_days_removes_31_days_and_drops_an_old_chain_only_when_safe(
    tmp_path: Path,
) -> None:
    config = make_config(tmp_path)
    add_attachment(config)
    tools = FakeTools()
    for day in range(0, 61):
        job.run_backup(config, tools, START + timedelta(days=day), "scheduled")
        if day == 59:
            # Before the second chain is 30 days old nothing of chain A may go: day 0 is restorable
            # only while the chain is whole, and its manifests stay while the chain is needed.
            assert (config.store / "att-20260101-full.tar.age").is_file()
            assert (config.store / "manifest-20260101.json").is_file()

    names = {p.name for p in config.store.iterdir()}
    day = lambda n: (START + timedelta(days=n)).strftime("%Y%m%d")  # noqa: E731
    assert f"db-{day(29)}.sql.gz.age" not in names  # 31 days old: removed
    assert f"db-{day(31)}.sql.gz.age" in names  # 29 days old: kept
    assert f"db-{day(30)}.sql.gz.age" in names  # exactly 30 days: kept
    assert f"db-{day(60)}.sql.gz.age" in names
    # Chain A (base day 0) is gone with its manifests; chain B (base day 30) is whole.
    assert not [n for n in names if day(0) in n or day(1) in n]
    assert f"att-{day(30)}-full.tar.age" in names
    assert f"manifest-{day(30)}.json" in names
    assert f"manifest-{day(45)}.json" in names
    assert f"att-{day(60)}-full.tar.age" in names  # chain C started on day 60


def test_a_chain_is_not_dropped_when_the_newer_full_set_does_not_verify(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    add_attachment(config)
    tools = FakeTools()
    for day in range(0, 30):
        job.run_backup(config, tools, START + timedelta(days=day), "scheduled")
    job.run_backup(config, tools, START + timedelta(days=30), "scheduled")  # chain B starts
    damaged = config.store / "att-20260131-full.tar.age"
    damaged.write_bytes(damaged.read_bytes() + b"x")

    removed = job.apply_retention(config.store, tools, START + timedelta(days=61))

    assert not [n for n in removed if "20260101" in n and n.startswith(("att-", "manifest-"))]
    assert (config.store / "att-20260101-full.tar.age").is_file()


def test_a_failed_dump_writes_no_manifest_and_a_failure_status_with_the_old_last_success(
    tmp_path: Path,
) -> None:
    config = make_config(tmp_path)
    tools = FakeTools()
    assert job.execute(config, tools, START, trigger="scheduled", if_stale=False) == 0
    tools.fail_dump = True

    status = job.execute(
        config, tools, START + timedelta(days=1), trigger="scheduled", if_stale=False
    )

    assert status == 1
    written = json.loads(config.status_file.read_text("utf-8"))
    assert written["result"] == "failure"
    assert written["last_success"] == "2026-01-01T01:30:00Z"
    assert "dump failed" in written["message"]
    assert not (config.store / "manifest-20260102.json").exists()
    assert not [p for p in config.store.iterdir() if "20260102" in p.name and p.suffix != ".part"]


@pytest.mark.tc("TC-226")
def test_too_little_space_exits_non_zero_writes_no_set_and_records_the_failure(
    tmp_path: Path,
) -> None:
    config = make_config(tmp_path, quota=job.INCREMENTAL_NEED - 1)
    tools = FakeTools()

    assert job.execute(config, tools, START, trigger="scheduled", if_stale=False) == 1

    assert tools.dump_calls == 0
    assert list(config.store.iterdir()) == []
    written = json.loads(config.status_file.read_text("utf-8"))
    assert (written["result"], written["last_success"]) == ("failure", None)
    assert "not enough space" in written["message"]


def test_a_success_writes_the_status_the_app_reads(tmp_path: Path) -> None:
    from opsmgmt import backup_status

    config = make_config(tmp_path)
    assert job.execute(config, FakeTools(), START, trigger="scheduled", if_stale=False) == 0
    data = json.loads(config.status_file.read_text("utf-8"))
    assert data["result"] == "success"
    assert data["last_success"] == "2026-01-01T01:30:00Z"
    assert backup_status.evaluate(data, START + timedelta(hours=1)).state == backup_status.OK
    assert backup_status.evaluate(data, START + timedelta(hours=27)).state == backup_status.WARNING


def test_the_catch_up_runs_only_when_the_last_success_is_more_than_26_hours_old(
    tmp_path: Path,
) -> None:
    config = make_config(tmp_path)
    tools = FakeTools()
    assert job.execute(config, tools, START, trigger="scheduled", if_stale=False) == 0
    calls = tools.dump_calls

    assert (
        job.execute(config, tools, START + timedelta(hours=26), trigger="catch-up", if_stale=True)
        == 0
    )
    assert tools.dump_calls == calls  # exactly 26 hours: not stale

    later = START + timedelta(hours=26, seconds=1)
    assert job.execute(config, tools, later, trigger="catch-up", if_stale=True) == 0
    assert tools.dump_calls == calls + 1


def test_no_status_file_counts_as_stale() -> None:
    assert job.is_stale({}, START)
    assert job.is_stale({"result": "failure", "last_success": "2026-01-01T00:00:00Z"}, START)
    assert job.is_stale({"result": "success", "last_success": "nonsense"}, START)


def test_only_real_attachment_files_are_listed_and_the_staging_directory_is_skipped(
    tmp_path: Path,
) -> None:
    config = make_config(tmp_path)
    name = add_attachment(config)
    (config.attachment_root / "incoming").mkdir()
    (config.attachment_root / "incoming" / f"{uuid.uuid4()}.part").write_bytes(b"x")
    # exist_ok: the sample attachment lands in a random two-hex directory, which is "ab" one time in
    # 256; the decoy file must be skipped either way.
    (config.attachment_root / "ab").mkdir(exist_ok=True)
    (config.attachment_root / "ab" / "notes.txt").write_bytes(b"x")
    assert list(job.scan_attachments(config.attachment_root)) == [name]


def test_new_or_changed_compares_name_size_and_time() -> None:
    previous = {"aa/1.png": [10, 1], "aa/2.png": [20, 2]}
    live = {"aa/1.png": [10, 1], "aa/2.png": [21, 2], "aa/3.png": [5, 3]}
    assert job.new_or_changed(live, previous) == ["aa/2.png", "aa/3.png"]
    assert job.new_or_changed(live, None) == ["aa/1.png", "aa/2.png", "aa/3.png"]


def test_the_environment_gives_the_documented_defaults() -> None:
    config = job.Config.from_environment({})
    assert config.quota_bytes == 50_000_000_000
    assert str(config.status_file).replace("\\", "/") == "/backup_status/backup.json"
    assert config.db_host == "db"
