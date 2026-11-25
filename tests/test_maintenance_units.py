"""INC-12 unit tests of the maintenance file rules (API-040, API-041; MOD-013): run locally.

The rules that decide which file a purge may delete, without a database: the queue uuid, the path
(built only by ``attachments.files``), links, the staging sweep and the rolled proxy logs. They map
to no TC; TC-246 (the same sweep against the real command and a queue) is in
``test_maintenance_jobs.py``. Every file is generated in a temporary folder.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any

import pytest

from attachments import files
from maintenance import proxy_logs, purge
from maintenance_support import run_command

NOW = 1_800_000_000.0


@pytest.fixture
def root(settings: Any, tmp_path: Path) -> Path:
    """A temporary attachment root with its ``incoming`` folder; returns the resolved root."""
    folder = tmp_path / "attachments"
    (folder / "incoming").mkdir(parents=True)
    settings.TRACKER_ATTACHMENT_ROOT = str(folder)
    return purge.real_root()


def aged(path: Path, seconds: float) -> Path:
    stamp = NOW - seconds
    if path.is_symlink():
        if os.utime not in os.supports_follow_symlinks:
            pytest.skip("this system cannot set the time of a link")
        os.utime(path, (stamp, stamp), follow_symlinks=False)
    else:
        os.utime(path, (stamp, stamp))
    return path


def link(target: Path, name: Path) -> None:
    try:
        name.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("this system cannot create symbolic links")


def final_file(token: uuid.UUID, code: int = 1, data: bytes = b"x") -> Path:
    path = files.final_path(token, code)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def part_file(root: Path, name: str, seconds: float) -> Path:
    path = root / "incoming" / name
    path.write_bytes(b"part")
    return aged(path, seconds)


# --- the queue uuid ----------------------------------------------------------------------


def test_only_a_version_4_uuid_is_accepted() -> None:
    token = uuid.uuid4()
    assert purge.as_token(token) == token
    assert purge.as_token(str(token)) == token
    assert purge.as_token(token.bytes) == token
    assert purge.as_token(str(token).encode("ascii")) == token
    for bad in (uuid.uuid1(), str(uuid.uuid1()), "not-a-uuid", "", None, 12, b"\xff" * 5):
        with pytest.raises(purge.BadRow):
            purge.as_token(bad)


# --- a final file ------------------------------------------------------------------------


def test_the_file_of_the_row_is_deleted_and_nothing_else(root: Path) -> None:
    token, other = uuid.uuid4(), uuid.uuid4()
    mine, theirs = final_file(token), final_file(other)
    again = final_file(token, 2)  # the same uuid with another extension is another path
    assert purge.remove_final(token, 1, root) is True
    assert not mine.exists() and theirs.exists() and again.exists()
    assert purge.remove_final(token, 1, root) is False  # already gone is not an error


def test_every_format_code_builds_its_own_extension() -> None:
    assert files.EXTENSIONS == {1: "png", 2: "jpg", 3: "webp", 4: "gif"}


def test_a_format_code_outside_the_allowlist_is_a_bad_row(root: Path) -> None:
    token = uuid.uuid4()
    path = final_file(token)
    for code in (0, 5, -1, 255):
        with pytest.raises(purge.BadRow):
            purge.remove_final(token, code, root)
    assert path.exists()


def test_a_missing_folder_means_the_file_is_already_gone(root: Path) -> None:
    assert purge.remove_final(uuid.uuid4(), 1, root) is False


def test_a_file_that_is_a_link_is_never_followed_or_deleted(root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"precious")
    token = uuid.uuid4()
    path = files.final_path(token, 1)
    path.parent.mkdir(parents=True)
    link(outside, path)
    with pytest.raises(purge.BadRow):
        purge.remove_final(token, 1, root)
    assert outside.read_bytes() == b"precious" and path.is_symlink()


def test_a_folder_that_is_a_link_out_of_the_root_is_a_bad_row(root: Path, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    token = uuid.uuid4()
    victim = elsewhere / f"{token}.png"
    victim.write_bytes(b"precious")
    link(elsewhere, root / str(token)[:2])
    with pytest.raises(purge.BadRow):
        purge.remove_final(token, 1, root)
    assert victim.read_bytes() == b"precious"


def test_a_directory_with_the_file_name_is_a_bad_row(root: Path) -> None:
    token = uuid.uuid4()
    files.final_path(token, 1).mkdir(parents=True)
    with pytest.raises(purge.BadRow):
        purge.remove_final(token, 1, root)


def test_a_missing_root_stops_the_job_instead_of_treating_every_file_as_gone(
    settings: Any, tmp_path: Path
) -> None:
    settings.TRACKER_ATTACHMENT_ROOT = str(tmp_path / "not-mounted")
    with pytest.raises(OSError):
        purge.real_root()


# --- the staging sweep (DC-002) ----------------------------------------------------------


def test_part_files_over_an_hour_old_go_and_the_rest_stays(root: Path) -> None:
    young = part_file(root, f"{uuid.uuid4()}.part", 3599)
    edge = part_file(root, f"{uuid.uuid4()}.part", 3600)
    old = part_file(root, f"{uuid.uuid4()}.part", 3601)
    very_old = part_file(root, f"{uuid.uuid4()}.part", 3 * 3600)
    notes = part_file(root, "notes.txt", 3 * 3600)
    upper = part_file(root, f"{uuid.uuid4()}".upper() + ".part", 3 * 3600)
    not_v4 = part_file(root, f"{uuid.uuid1()}.part", 3 * 3600)
    short = part_file(root, "abc.part", 3 * 3600)
    live = aged(final_file(uuid.uuid4()), 400 * 86400)
    future = part_file(root, f"{uuid.uuid4()}.part", -3600)

    assert purge.sweep_incoming(NOW, root) == (2, 0)
    gone = [old, very_old]
    kept = [young, edge, notes, upper, not_v4, short, live, future]
    assert [path.exists() for path in gone] == [False, False]
    assert all(path.exists() for path in kept)


def test_a_part_name_that_is_a_link_is_skipped_and_its_target_kept(
    root: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"precious")
    name = root / "incoming" / f"{uuid.uuid4()}.part"
    link(outside, name)
    aged(name, 3 * 3600)
    assert purge.sweep_incoming(NOW, root) == (0, 1)
    assert outside.read_bytes() == b"precious" and name.is_symlink()


def test_an_incoming_folder_that_is_a_link_is_refused(root: Path, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    victim = elsewhere / f"{uuid.uuid4()}.part"
    victim.write_bytes(b"precious")
    aged(victim, 3 * 3600)
    (root / "incoming").rmdir()
    link(elsewhere, root / "incoming")
    with pytest.raises(purge.BadRow):
        purge.sweep_incoming(NOW, root)
    assert victim.exists()


def test_a_missing_incoming_folder_is_nothing_to_sweep(root: Path) -> None:
    (root / "incoming").rmdir()
    assert purge.sweep_incoming(NOW, root) == (0, 0)


# --- the rolled proxy logs ---------------------------------------------------------------


@pytest.mark.tc("TC-196")
def test_only_rolled_files_older_than_30_days_are_deleted(tmp_path: Path) -> None:
    day = 86400
    rolled = "access-2026-10-01T03-30-00.123.log"
    zipped = "access-2026-10-01T03-30-00.123.log.gz"
    names = {
        "rolled": (rolled, 31 * day, False),
        "zipped": (zipped, 45 * day, False),
        "young": ("access-2026-11-20T03-30-00.000.log", 29 * day, True),
        "edge": ("access-2026-10-25T03-30-00.000.log", 30 * day, True),
        "active": ("access.log", 400 * day, True),
        "other": ("error.log", 400 * day, True),
        "lookalike": ("access-2026-10-01T03-30-00.123.log.bak", 400 * day, True),
        "newline": ("access-2026-10-01T03-30-00.123.log\n", 400 * day, True),
    }
    paths = {}
    for key, (name, age, _) in names.items():
        try:
            path = tmp_path / name
            path.write_bytes(b"log")
        except OSError:
            continue  # a name this file system cannot hold
        aged(path, age)
        paths[key] = path
    deleted, skipped = proxy_logs.purge_rolled_logs(tmp_path, NOW)
    assert (deleted, skipped) == (2, 0)
    for key, path in paths.items():
        assert path.exists() == names[key][2], key


def test_a_rolled_name_that_is_a_link_or_a_folder_is_skipped(tmp_path: Path) -> None:
    outside = tmp_path / "outside.log"
    outside.write_bytes(b"precious")
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    folder = log_dir / "access-2026-10-01T03-30-00.000.log"
    folder.mkdir()
    aged(folder, 400 * 86400)
    shortcut = log_dir / "access-2026-10-01T03-30-00.001.log"
    link(outside, shortcut)
    aged(shortcut, 400 * 86400)
    assert proxy_logs.purge_rolled_logs(log_dir, NOW) == (0, 2)
    assert outside.read_bytes() == b"precious" and folder.is_dir() and shortcut.is_symlink()


@pytest.mark.tc("TC-196")
def test_the_proxy_log_command_reports_and_never_touches_the_active_file(
    settings: Any, tmp_path: Path
) -> None:
    settings.TRACKER_PROXY_LOG_DIR = str(tmp_path)
    active = tmp_path / "access.log"
    active.write_bytes(b"log")
    old = tmp_path / "access-2020-01-01T00-00-00.000.log"
    old.write_bytes(b"log")
    os.utime(old, (1_000_000_000, 1_000_000_000))
    os.utime(active, (1_000_000_000, 1_000_000_000))
    code, out, err = run_command("purge_proxy_logs")
    assert code == 0 and err == "" and "Deleted 1 rolled proxy log files" in out
    assert active.exists() and not old.exists()


def test_the_proxy_log_command_fails_when_the_folder_is_missing(
    settings: Any, tmp_path: Path
) -> None:
    settings.TRACKER_PROXY_LOG_DIR = str(tmp_path / "not-mounted")
    code, _, err = run_command("purge_proxy_logs")
    assert code == 1 and "could not be read" in err
