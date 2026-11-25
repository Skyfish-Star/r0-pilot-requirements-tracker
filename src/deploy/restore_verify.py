"""``restore_verify``: the operator tool that checks a backup set and streams it (API-046).

Run on the trusted workstation, never on the NAS (ADR-009, SEC-090, SEC-091, SEC-098). It needs
Python 3.12 or later (standard library only), ``minisign`` and ``age``, and holds the minisign
public key, its offline fingerprint and the age identity. Files are copied from the backup store
to the workstation first (the folder given by ``--store``).

``fingerprint --public-key FILE``
    Prints the fingerprint of the public key (SHA-256 of the key bytes), to compare with the
    offline copy of the fingerprint.

``verify ...``
    Compares the fingerprint with the offline value, verifies the signature of the manifest of
    the chosen night and of every earlier manifest back to the full set that starts the chain,
    checks sequence numbers and previous-manifest hashes, and checks every file the restore needs
    (size, sha256, signature). It refuses an unsigned, altered, out-of-sequence or incomplete
    set, and loads nothing. It writes the restore record.

``restore ...``
    The same checks, and only if all pass: decrypts on this machine and streams the plaintext to
    the commands given by ``--db-sink`` and ``--att-sink`` (and ``--ledger-sink`` when the ledger
    copy is needed), for example a command that runs ``ssh <nas> docker compose exec -T db ...``.
    No decrypted file is written here and no identity leaves this machine. The sinks are
    commands without a shell: the text is split like a shell would, and the first word is the
    program. Attachment sets are streamed base first, then every increment in order.

The restore record (``--record-out``) holds the date, the key fingerprints, the manifests and
files used with their sums, the counts of the manifest, the result, and the wipe steps.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import gzip
import hashlib
import json
import shlex

# Only age, minisign and the sink commands run, by argument list, never through a shell.
import subprocess  # nosec B404
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

CHUNK: Final = 1024 * 1024
WIPE_STEPS: Final = (
    "Delete every file copied from the backup store to this workstation (use secure delete where "
    "the file system allows) as soon as the restore is confirmed.",
    "Remove the age identity from this workstation, or lock it back into the password manager; "
    "it must not stay in a temporary folder, a shell history line or a synced folder.",
    "On the NAS, drop the scratch database used for the check of the counts, and confirm that no "
    "plaintext dump or tar file was written there (SEC-091).",
    "Clear the terminal scroll-back and the shell history lines that held the sink commands.",
    "Keep this record with the procedure document and remove any copy from shared folders.",
)

Verifier = Callable[[Path, Path], bool]


class Refused(Exception):  # noqa: N818 - the set is refused; the text is the reason
    """The set is not good enough to restore from; the message is the reason."""


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sig_path(path: Path) -> Path:
    return path.with_name(path.name + ".minisig")


def key_fingerprint(public_key_file: Path) -> str:
    """SHA-256 (hex) of the key bytes in a minisign public key file."""
    lines = [
        line.strip()
        for line in public_key_file.read_text("utf-8").splitlines()
        if line.strip() and not line.startswith("untrusted comment:")
    ]
    if len(lines) != 1:
        raise Refused("the public key file is not a minisign public key")
    try:
        raw = base64.b64decode(lines[0], validate=True)
    except (binascii.Error, ValueError) as exc:
        raise Refused("the public key file is not a minisign public key") from exc
    if len(raw) != 42 or raw[:2] != b"Ed":
        raise Refused("the public key file is not a minisign public key")
    return hashlib.sha256(raw).hexdigest()


def run_tool(command: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
    """Run a fixed tool (minisign) with an argument list, never through a shell."""
    return subprocess.run(command, check=False, **options)  # noqa: S603  # nosec B603


def start_tool(command: list[str], **options: Any) -> subprocess.Popen[bytes]:
    """Start age or an operator-given sink command with an argument list, never through a shell."""
    return subprocess.Popen(command, **options)  # noqa: S603  # nosec B603


def minisign_verifier(public_key_file: Path) -> Verifier:
    def verify(path: Path, signature: Path) -> bool:
        command = ["minisign", "-V", "-q", "-p", str(public_key_file)]
        command += ["-m", str(path), "-x", str(signature)]
        result = run_tool(command, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
        return result.returncode == 0

    return verify


@dataclass
class Plan:
    """What a verified restore uses, in the order it is applied."""

    label: str
    manifests: list[dict[str, Any]]  # the chain, base first; each with its file's sha256
    database: Path
    ledger: Path | None
    attachment_sets: list[Path]
    counts: dict[str, Any]
    files: list[dict[str, str]]


def _load(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise Refused(f"{path.name} cannot be read as a manifest") from exc
    if not isinstance(data, dict) or not isinstance(data.get("sequence"), int):
        raise Refused(f"{path.name} is not a manifest")
    return data


def _check_file(store: Path, entry: dict[str, Any], verify: Verifier) -> Path:
    path = store / str(entry["name"])
    if not path.is_file():
        raise Refused(f"incomplete set: {entry['name']} is missing")
    if path.stat().st_size != entry["size"] or sha256_of(path) != entry["sha256"]:
        raise Refused(f"{entry['name']} does not match its manifest (altered or damaged)")
    signature = sig_path(path)
    if not signature.is_file():
        raise Refused(f"{entry['name']} is not signed")
    if not verify(path, signature):
        raise Refused(f"the signature of {entry['name']} does not verify")
    return path


def verify_set(store: Path, label: str, verify: Verifier) -> Plan:
    """Verify the chain for night ``label`` and return the plan, or raise ``Refused``."""
    target_path = store / f"manifest-{label}.json"
    if not target_path.is_file():
        raise Refused(f"there is no manifest for {label}")
    by_hash = {sha256_of(p): p for p in store.glob("manifest-*.json")}

    chain: list[tuple[Path, dict[str, Any]]] = []
    path = target_path
    while True:
        manifest = _load(path)
        signature = sig_path(path)
        if not signature.is_file():
            raise Refused(f"{path.name} is not signed")
        if not verify(path, signature):
            raise Refused(f"the signature of {path.name} does not verify")
        chain.insert(0, (path, manifest))
        if manifest.get("label") == manifest.get("chain_base"):
            if manifest.get("kind") != "full":
                raise Refused(f"{path.name} starts a chain but is not a full set")
            break
        previous = by_hash.get(str(manifest.get("previous_manifest_sha256")))
        if previous is None:
            raise Refused(f"out of sequence: the manifest before {path.name} is missing or altered")
        path = previous
        if _load(path).get("sequence") != manifest["sequence"] - 1:
            raise Refused(f"out of sequence: {path.name} does not precede {manifest['sequence']}")
        if _load(path).get("chain_base") != manifest["chain_base"]:
            raise Refused(f"out of sequence: {path.name} belongs to another chain")

    files: list[dict[str, str]] = []
    attachment_sets: list[Path] = []
    database: Path | None = None
    ledger: Path | None = None
    for position, (manifest_path, manifest) in enumerate(chain):
        last = position == len(chain) - 1
        files.append({"name": manifest_path.name, "sha256": sha256_of(manifest_path)})
        for entry in manifest["files"]:
            role = entry["role"]
            if role == "attachments" or (last and role in ("db", "ledger", "catalog")):
                checked = _check_file(store, entry, verify)
                files.append({"name": checked.name, "sha256": str(entry["sha256"])})
                if role == "attachments":
                    attachment_sets.append(checked)
                elif role == "db":
                    database = checked
                elif role == "ledger":
                    ledger = checked
    if database is None:
        raise Refused("incomplete set: the manifest lists no database dump")
    expected_sets = len(chain)
    if len(attachment_sets) != expected_sets:
        raise Refused("incomplete set: an attachment set of the chain is missing from its manifest")
    return Plan(
        label=label,
        manifests=[
            {"label": m["label"], "sequence": m["sequence"], "sha256": sha256_of(p)}
            for p, m in chain
        ],
        database=database,
        ledger=ledger,
        attachment_sets=attachment_sets,
        counts=chain[-1][1]["counts"],
        files=files,
    )


def stream_decrypted(encrypted: Path, identity: Path, sink_command: str, *, gunzip: bool) -> None:
    """``age -d`` the file on this machine and feed the plaintext to the sink command."""
    sink = start_tool(shlex.split(sink_command), stdin=subprocess.PIPE)
    decrypt = start_tool(["age", "-d", "-i", str(identity), str(encrypted)], stdout=subprocess.PIPE)
    if sink.stdin is None or decrypt.stdout is None:
        raise Refused("the streams could not be opened; the restore did not start")
    source: Any = gzip.GzipFile(fileobj=decrypt.stdout) if gunzip else decrypt.stdout
    try:
        for chunk in iter(lambda: source.read(CHUNK), b""):
            sink.stdin.write(chunk)
    finally:
        sink.stdin.close()
    if decrypt.wait() != 0 or sink.wait() != 0:
        raise Refused(f"streaming {encrypted.name} failed; the restore is incomplete")


def write_record(path: Path | None, record: dict[str, Any]) -> None:
    text = json.dumps(record, indent=2, sort_keys=True) + "\n"
    if path is None:
        sys.stdout.write(text)
    else:
        path.write_text(text, encoding="utf-8")


def build_record(
    label: str,
    computed: str | None,
    expected: str,
    result: str,
    reason: str | None,
    plan: Plan | None,
) -> dict[str, Any]:
    return {
        "date": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "label": label,
        "result": result,
        "refusal": reason,
        "public_key_fingerprint": {
            "computed": computed,
            "offline": expected,
            "match": computed is not None and computed == expected,
        },
        "manifests": plan.manifests if plan else [],
        "files": plan.files if plan else [],
        "counts": plan.counts if plan else {},
        "wipe_steps": list(WIPE_STEPS),
    }


def normalise(fingerprint: str) -> str:
    return "".join(fingerprint.split()).lower()


def run(args: argparse.Namespace, verify: Verifier | None = None) -> int:
    expected = normalise(args.expected_fingerprint)
    computed: str | None = None
    plan: Plan | None = None
    try:
        computed = key_fingerprint(args.public_key)
        if computed != expected:
            raise Refused("the public key fingerprint does not match the offline copy")
        checker = verify or minisign_verifier(args.public_key)
        plan = verify_set(args.store, args.label, checker)
        if args.command == "restore":
            stream_decrypted(plan.database, args.age_identity, args.db_sink, gunzip=True)
            if plan.ledger is not None and args.ledger_sink:
                stream_decrypted(plan.ledger, args.age_identity, args.ledger_sink, gunzip=False)
            for part in plan.attachment_sets:
                stream_decrypted(part, args.age_identity, args.att_sink, gunzip=False)
    except Refused as exc:
        write_record(
            args.record_out, build_record(args.label, computed, expected, "refused", str(exc), plan)
        )
        sys.stderr.write(f"restore_verify: REFUSED: {exc}\n")
        return 1
    result = "restored" if args.command == "restore" else "verified"
    write_record(args.record_out, build_record(args.label, computed, expected, result, None, plan))
    sys.stderr.write(f"restore_verify: {result}: night {args.label}\n")
    return 0


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="restore_verify.py")
    sub = top.add_subparsers(dest="command", required=True)
    fp = sub.add_parser("fingerprint", help="print the fingerprint of the public key")
    fp.add_argument("--public-key", type=Path, required=True)
    for name in ("verify", "restore"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--store", type=Path, required=True, help="folder with the copied files")
        cmd.add_argument(
            "--label", required=True, help="the night to restore, for example 20261125"
        )
        cmd.add_argument("--public-key", type=Path, required=True)
        cmd.add_argument("--expected-fingerprint", required=True, help="from the offline copy")
        cmd.add_argument("--record-out", type=Path, help="write the restore record here")
        if name == "restore":
            cmd.add_argument("--age-identity", type=Path, required=True)
            cmd.add_argument("--db-sink", required=True, help="command that receives the SQL dump")
            cmd.add_argument("--att-sink", required=True, help="command that unpacks a tar stream")
            cmd.add_argument("--ledger-sink", help="command that receives the ledger copy")
    return top


def main(argv: list[str]) -> int:
    args = parser().parse_args(argv[1:])
    if args.command == "fingerprint":
        try:
            sys.stdout.write(key_fingerprint(args.public_key) + "\n")
        except Refused as exc:
            sys.stderr.write(f"restore_verify: {exc}\n")
            return 1
        return 0
    return run(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
