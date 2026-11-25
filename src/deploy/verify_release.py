"""``verify_release``: the operator check of a release (API-045, NFR-011, SEC-063, SEC-096).

Needs Python 3.12 or later (standard library only) and, for the checks that read Docker, the
``docker`` command. Images are built on the workstation and reach the NAS as tar files
(``docker save`` and ``docker load``, no registry, ADR-014). The release record written at build
time holds, per image, the image ID and the sha256 of the tar file.

``record --out FILE --tar-dir DIR --image NAME=REFERENCE ...``
    Workstation, after ``docker save``: writes the release record (reads the image IDs).
``tars --record FILE --tar-dir DIR``
    NAS, BEFORE ``docker load``: fails on any tar sha256 that differs from the record.
``images --record FILE``
    NAS, AFTER ``docker load``: fails on any image ID that differs from the record.
``compose --file compose.yaml [--config-json FILE]``
    Fails if a service does not set ``pull_policy: never`` (a missing image must stop the start,
    not pull an unscanned one). Reads ``docker compose config --format json``.
``sbom --sbom FILE [--static-dir DIR] [--record FILE]``
    Fails if the SBOM lacks HTMX, the drag library, segno (the QR library), the Bootstrap CSS,
    the Lucide icon files (with the licence notice file present) or the mascot SVG files, and
    fails if the SBOM, the release record or the static folder lists a Bootstrap JavaScript file
    (SD-16: no Bootstrap JavaScript is shipped).

Every check prints one ``FAIL`` line per problem and exits 1, or prints ``OK`` and exits 0.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re

# Only fixed tools (docker) run, by argument list, never through a shell.
import subprocess  # nosec B404
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

CHUNK: Final = 1024 * 1024
BOOTSTRAP_JS: Final = re.compile(r"bootstrap[^/\\]*\.js$", re.IGNORECASE)
LICENCE_NOTICE: Final = "LICENSE-lucide"
# Each requirement: (what the operator reads, substrings of which one must be in a component name).
REQUIRED_COMPONENTS: Final = (
    ("HTMX", ("htmx",)),
    ("the drag library (SortableJS)", ("sortable",)),
    ("segno (the QR library)", ("segno",)),
    ("the Bootstrap CSS", ("bootstrap.min.css", "bootstrap-css", "bootstrap css")),
    ("the Lucide SVG files", ("lucide",)),
    ("the mascot SVG files", ("mascot-",)),
)

ImageId = Callable[[str], str]


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_docker(command: list[str]) -> subprocess.CompletedProcess[str]:
    """Run the docker command with an argument list, never through a shell."""
    return subprocess.run(  # noqa: S603  # nosec B603
        command, capture_output=True, text=True, check=False, timeout=120
    )


def docker_image_id(reference: str) -> str:
    result = run_docker(["docker", "image", "inspect", "--format", "{{.Id}}", reference])
    if result.returncode != 0:
        raise ValueError(f"docker does not know the image {reference}")
    return result.stdout.strip()


def make_record(tar_dir: Path, images: dict[str, str], image_id: ImageId) -> dict[str, Any]:
    entries = []
    for name, reference in images.items():
        tar = tar_dir / f"{name}.tar"
        entries.append(
            {
                "name": name,
                "reference": reference,
                "id": image_id(reference),
                "tar": tar.name,
                "tar_sha256": sha256_of(tar),
            }
        )
    return {
        "format": 1,
        "created": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "images": entries,
    }


def check_tars(record: dict[str, Any], tar_dir: Path) -> list[str]:
    """Problems with the tar files, to be checked before ``docker load``."""
    problems: list[str] = []
    for entry in record["images"]:
        path = tar_dir / str(entry["tar"])
        if not path.is_file():
            problems.append(f"the tar file {entry['tar']} is missing")
        elif sha256_of(path) != entry["tar_sha256"]:
            problems.append(f"the sha256 of {entry['tar']} differs from the release record")
    return problems


def check_images(record: dict[str, Any], image_id: ImageId) -> list[str]:
    """Problems with the loaded images: the ID of each must equal the one recorded."""
    problems: list[str] = []
    for entry in record["images"]:
        try:
            actual = image_id(str(entry["reference"]))
        except ValueError as exc:
            problems.append(str(exc))
            continue
        if actual != entry["id"]:
            problems.append(f"the image ID of {entry['reference']} differs from the release record")
    return problems


def check_compose(config: dict[str, Any]) -> list[str]:
    """Every service must set ``pull_policy: never`` (NFR-011, ADR-014)."""
    services = config.get("services")
    if not isinstance(services, dict) or not services:
        return ["the compose configuration lists no service"]
    return [
        f"the service {name} does not set pull_policy: never"
        for name, service in sorted(services.items())
        if not isinstance(service, dict) or service.get("pull_policy") != "never"
    ]


def _names(sbom: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for component in sbom.get("components", []):
        for key in ("name", "purl", "bom-ref"):
            value = component.get(key)
            if isinstance(value, str):
                names.append(value.lower())
    return names


def check_sbom(
    sbom: dict[str, Any], record: dict[str, Any] | None, static_dir: Path | None
) -> list[str]:
    """Problems with the SBOM (and the release record and static folder, when given)."""
    problems: list[str] = []
    names = _names(sbom)
    for label, needles in REQUIRED_COMPONENTS:
        if not any(needle in name for needle in needles for name in names):
            problems.append(f"the SBOM does not list {label}")
    if static_dir is not None and not (static_dir / LICENCE_NOTICE).is_file():
        problems.append(f"the licence notice file {LICENCE_NOTICE} is not next to the Lucide files")
    listed = list(names)
    if record is not None:
        listed += [str(f).lower() for f in record.get("static_files", [])]
    if static_dir is not None:
        listed += [str(p).lower() for p in static_dir.rglob("*.js")]
    if any(BOOTSTRAP_JS.search(entry) for entry in listed):
        problems.append(
            "a Bootstrap JavaScript file is listed or present (SD-16: it is not shipped)"
        )
    return problems


def _compose_config(file: Path, config_json: Path | None) -> dict[str, Any]:
    if config_json is not None:
        data = json.loads(config_json.read_text("utf-8"))
    else:
        result = run_docker(
            ["docker", "compose", "--file", str(file), "config", "--format", "json"]
        )
        if result.returncode != 0:
            raise ValueError("docker compose could not read the compose file")
        data = json.loads(result.stdout)
    if not isinstance(data, dict):
        raise ValueError("the compose configuration is not an object")
    return data


def _load_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text("utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} is not a JSON object")
    return data


def _report(problems: list[str]) -> int:
    for problem in problems:
        sys.stdout.write(f"FAIL: {problem}\n")
    if problems:
        return 1
    sys.stdout.write("OK\n")
    return 0


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="verify_release.py")
    sub = top.add_subparsers(dest="command", required=True)
    rec = sub.add_parser("record")
    rec.add_argument("--out", type=Path, required=True)
    rec.add_argument("--tar-dir", type=Path, required=True)
    rec.add_argument("--image", action="append", required=True, help="NAME=REFERENCE")
    tars = sub.add_parser("tars")
    tars.add_argument("--record", type=Path, required=True)
    tars.add_argument("--tar-dir", type=Path, required=True)
    images = sub.add_parser("images")
    images.add_argument("--record", type=Path, required=True)
    comp = sub.add_parser("compose")
    comp.add_argument("--file", type=Path, required=True)
    comp.add_argument("--config-json", type=Path, help="use this output of 'compose config'")
    sbom = sub.add_parser("sbom")
    sbom.add_argument("--sbom", type=Path, required=True)
    sbom.add_argument("--static-dir", type=Path)
    sbom.add_argument("--record", type=Path)
    return top


def main(argv: list[str], image_id: ImageId = docker_image_id) -> int:
    args = parser().parse_args(argv[1:])
    try:
        if args.command == "record":
            pairs = dict(item.split("=", 1) for item in args.image)
            record = make_record(args.tar_dir, pairs, image_id)
            args.out.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            return 0
        if args.command == "tars":
            return _report(check_tars(_load_json(args.record), args.tar_dir))
        if args.command == "images":
            return _report(check_images(_load_json(args.record), image_id))
        if args.command == "compose":
            return _report(check_compose(_compose_config(args.file, args.config_json)))
        record_data = _load_json(args.record) if args.record else None
        return _report(check_sbom(_load_json(args.sbom), record_data, args.static_dir))
    except (OSError, ValueError, KeyError) as exc:
        sys.stdout.write(f"FAIL: {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
