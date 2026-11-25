"""Tests of ``verify_release`` (API-045, NFR-011, SEC-063, SEC-096).

Extra tests that map to no phase 4 TC (the deployment cases that use the script are phase 6).
Docker is replaced by a function that returns image IDs from a table.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from deploy import verify_release as vr

IDS = {"tracker:1": "sha256:" + "a" * 64, "imgworker:1": "sha256:" + "b" * 64}


def fake_id(reference: str) -> str:
    try:
        return IDS[reference]
    except KeyError:
        raise ValueError(f"docker does not know the image {reference}") from None


@pytest.fixture
def release(tmp_path: Path) -> tuple[dict, Path]:
    for name in ("tracker", "imgworker"):
        (tmp_path / f"{name}.tar").write_bytes(f"tar of {name}".encode())
    record = vr.make_record(tmp_path, {"tracker": "tracker:1", "imgworker": "imgworker:1"}, fake_id)
    return record, tmp_path


def test_a_good_release_passes_both_checks(release: tuple[dict, Path]) -> None:
    record, tar_dir = release
    assert vr.check_tars(record, tar_dir) == []
    assert vr.check_images(record, fake_id) == []


@pytest.mark.tc("TC-194")
def test_a_changed_tar_fails_before_docker_load(release: tuple[dict, Path]) -> None:
    record, tar_dir = release
    (tar_dir / "tracker.tar").write_bytes(b"changed")
    assert vr.check_tars(record, tar_dir) == [
        "the sha256 of tracker.tar differs from the release record"
    ]
    (tar_dir / "imgworker.tar").unlink()
    assert "the tar file imgworker.tar is missing" in vr.check_tars(record, tar_dir)


@pytest.mark.tc("TC-194")
def test_a_different_image_id_fails_after_the_load(release: tuple[dict, Path]) -> None:
    record, _ = release
    changed = {**IDS, "tracker:1": "sha256:" + "c" * 64}
    problems = vr.check_images(record, lambda ref: changed[ref])
    assert problems == ["the image ID of tracker:1 differs from the release record"]
    assert vr.check_images(record, lambda ref: fake_id("nothing")) != []


@pytest.mark.tc("TC-194")
def test_every_service_must_set_pull_policy_never() -> None:
    good = {"services": {"app": {"pull_policy": "never"}, "db": {"pull_policy": "never"}}}
    assert vr.check_compose(good) == []
    bad = {
        "services": {"app": {"pull_policy": "never"}, "db": {}, "proxy": {"pull_policy": "always"}}
    }
    assert vr.check_compose(bad) == [
        "the service db does not set pull_policy: never",
        "the service proxy does not set pull_policy: never",
    ]
    assert vr.check_compose({}) == ["the compose configuration lists no service"]


def _sbom(*names: str) -> dict:
    return {"components": [{"name": name, "type": "file"} for name in names]}


GOOD = (
    "htmx.org",
    "sortablejs",
    "segno",
    "static/css/bootstrap.min.css",
    "lucide",
    "static/img/mascot-ok.svg",
)


def test_an_sbom_with_every_vendored_item_passes(tmp_path: Path) -> None:
    (tmp_path / "LICENSE-lucide").write_text("ISC", encoding="utf-8")
    assert vr.check_sbom(_sbom(*GOOD), None, tmp_path) == []


def test_an_sbom_without_segno_or_the_licence_notice_fails(tmp_path: Path) -> None:
    problems = vr.check_sbom(_sbom(*[n for n in GOOD if n != "segno"]), None, tmp_path)
    assert "the SBOM does not list segno (the QR library)" in problems
    assert any("LICENSE-lucide" in p for p in problems)


def test_a_bootstrap_javascript_file_fails_in_the_sbom_the_record_or_the_folder(
    tmp_path: Path,
) -> None:
    (tmp_path / "LICENSE-lucide").write_text("ISC", encoding="utf-8")
    in_sbom = vr.check_sbom(_sbom(*GOOD, "static/js/bootstrap.bundle.min.js"), None, tmp_path)
    assert any("Bootstrap JavaScript" in p for p in in_sbom)
    in_record = vr.check_sbom(_sbom(*GOOD), {"static_files": ["js/bootstrap.min.js"]}, tmp_path)
    assert any("Bootstrap JavaScript" in p for p in in_record)
    (tmp_path / "bootstrap.bundle.js").write_text("x", encoding="utf-8")
    on_disk = vr.check_sbom(_sbom(*GOOD), None, tmp_path)
    assert any("Bootstrap JavaScript" in p for p in on_disk)


def test_the_command_line_writes_the_record_and_reports(
    release: tuple[dict, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _, tar_dir = release
    out = tmp_path / "release.json"
    assert (
        vr.main(
            [
                "x",
                "record",
                "--out",
                str(out),
                "--tar-dir",
                str(tar_dir),
                "--image",
                "tracker=tracker:1",
            ],
            fake_id,
        )
        == 0
    )
    assert json.loads(out.read_text("utf-8"))["images"][0]["id"] == IDS["tracker:1"]
    assert vr.main(["x", "tars", "--record", str(out), "--tar-dir", str(tar_dir)], fake_id) == 0
    assert capsys.readouterr().out.strip() == "OK"
    (tar_dir / "tracker.tar").write_bytes(b"changed")
    assert vr.main(["x", "tars", "--record", str(out), "--tar-dir", str(tar_dir)], fake_id) == 1
    assert "FAIL:" in capsys.readouterr().out
