"""The backup job (MOD-012, API-042, ADR-009, SEC-055, SEC-056, SEC-066, SEC-090, SEC-092).

``python3 backup_job.py run [--on-demand] [--if-stale]`` writes one signed backup set into the
store, or a failure into ``backup.json``, and exits non-zero on failure. It runs in the backup
image (Python 3.12 from the distribution, standard library only; the dump comes from the MariaDB
client of the same series as the server, encryption from ``age``, signatures from ``minisign``).

One night, in this order (ADR-009):

1. Sets without a signed manifest (a stopped run) are removed; they are never usable.
2. Space check against the quota (SEC-092): 3 GB on an incremental night, the live attachment
   total plus 3 GB on a night that starts a new full set. Too little space writes the failure and
   exits without writing a set. The quota is ``BACKUP_QUOTA_BYTES`` (the DSM shared-folder quota,
   50,000,000,000 bytes); the job cannot ask DSM, so it counts what the store holds and also
   respects the free space of the file system.
3. Full dump of ``tracker`` and ``tracker_audit`` (account ``backup``), gzip, age,
   ``db-<label>.sql.gz.age``. ``tracker_ops`` holds sessions and counters and is not backed up.
4. Attachments: files are immutable, so new or changed files are those missing from the previous
   catalog (name, size, modification time): ``att-<label>-inc.tar.age``. A new chain starts, with
   ``att-<label>-full.tar.age``, when the chain base is 30 days old or no catalog exists.
5. A copy of the anonymisation ledger, and the catalog (plain: the job holds only the public age
   key and could not read an encrypted catalog; it holds file names, sizes and times only).
6. Every file is signed (``.minisig``). The manifest lists the night's files with sha256 sums, the
   counts, the chain base, the sequence number and the sha256 of the previous manifest; it is
   signed and renamed into place last, so a night counts only when its manifest exists.
7. Retention (SEC-066, AD-15), then ``backup.json``.

The job never prints a password, a key or a path of a secret into the status file or the log.
Every file is written as ``<name>.part`` and renamed when finished.
"""

from __future__ import annotations

import argparse
import contextlib
import gzip
import hashlib
import json
import os
import re
import shutil

# Only fixed tools (mariadb, age and minisign) run, by argument list, never through a shell.
import subprocess  # nosec B404
import sys
import tarfile
import tempfile
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import IO, Any, Final, Protocol

GB: Final = 1_000_000_000
INCREMENTAL_NEED: Final = 3 * GB
DEFAULT_QUOTA: Final = 50 * GB
STALE_AFTER: Final = timedelta(hours=26)
RETENTION: Final = timedelta(days=30)
CHAIN_AGE: Final = timedelta(days=30)
MANIFEST_FORMAT: Final = 1
TIME_FORMAT: Final = "%Y-%m-%dT%H:%M:%SZ"
CHUNK: Final = 1024 * 1024
ATTACHMENT_NAME: Final = re.compile(
    r"^[0-9a-f]{2}/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r"\.(png|jpg|webp|gif)$"
)
SET_FILE: Final = re.compile(r"^(db|att|ledger|catalog|manifest)-(\d{8}(?:-\d+)?)[.-]")


class BackupError(Exception):
    """A run that cannot continue; the message goes to ``backup.json`` and the log (no secret)."""


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime(TIME_FORMAT)


def parse_time(text: str) -> datetime:
    return datetime.strptime(text, TIME_FORMAT).replace(tzinfo=UTC)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sig_path(path: Path) -> Path:
    return path.with_name(path.name + ".minisig")


@dataclass(frozen=True)
class Config:
    store: Path
    status_file: Path
    attachment_root: Path
    ledger_file: Path
    quota_bytes: int
    secrets_dir: Path
    db_host: str
    db_port: str
    lock_file: Path

    @staticmethod
    def from_environment(env: dict[str, str] | None = None) -> Config:
        e = os.environ if env is None else env
        return Config(
            store=Path(e.get("BACKUP_STORE", "/backup")),
            status_file=Path(e.get("BACKUP_STATUS_FILE", "/backup_status/backup.json")),
            attachment_root=Path(e.get("TRACKER_ATTACHMENT_ROOT", "/data/attachments")),
            ledger_file=Path(e.get("TRACKER_LEDGER_PATH", "/ledger/anonymisations.jsonl")),
            quota_bytes=int(e.get("BACKUP_QUOTA_BYTES", str(DEFAULT_QUOTA))),
            secrets_dir=Path(e.get("BACKUP_SECRETS_DIR", "/run/secrets")),
            db_host=e.get("DB_HOST", "db"),
            db_port=e.get("DB_PORT", "3306"),
            lock_file=Path(
                e.get("BACKUP_LOCK_FILE", str(Path(tempfile.gettempdir()) / "backup.lock"))
            ),
        )


class Tools(Protocol):
    """What the job needs from the outside: the dump, encryption, signatures and counts."""

    def dump(self) -> Iterator[bytes]: ...

    def open_encrypted(self, target: Path) -> contextlib.AbstractContextManager[IO[bytes]]: ...

    def sign(self, path: Path, signature: Path) -> None: ...

    def verify(self, path: Path, signature: Path) -> bool: ...

    def counts(self) -> dict[str, int]: ...


class RealTools:
    """``mariadb-dump``, ``mariadb``, ``age`` and ``minisign`` as child processes (no shell)."""

    def __init__(self, config: Config, work_dir: Path) -> None:
        self.config = config
        self.work_dir = work_dir
        self._public_key: Path | None = None
        self._client_file: Path | None = None
        self._password: str | None = None  # read in __enter__; kept only to redact errors

    # -- database ------------------------------------------------------------------------------
    def _client_options(self) -> Path:
        """A 0600 option file on the tmpfs holds the password, so it is never a command line."""
        if self._client_file is None:
            password = (self.config.secrets_dir / "db_backup_password").read_text("utf-8").strip()
            self._password = password
            descriptor, name = tempfile.mkstemp(prefix="client-", suffix=".cnf", dir=self.work_dir)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(f"[client]\npassword={password}\n")
            self._client_file = Path(name)
        return self._client_file

    def _connection(self) -> list[str]:
        return [
            f"--defaults-extra-file={self._client_options()}",
            f"--host={self.config.db_host}",
            f"--port={self.config.db_port}",
            "--user=backup",
        ]

    def dump(self) -> Iterator[bytes]:
        command = [
            "mariadb-dump",
            *self._connection(),
            "--single-transaction",
            "--routines",
            "--databases",
            "tracker",
            "tracker_audit",
        ]
        with tempfile.TemporaryFile() as errors:
            proc = start_tool(command, stdout=subprocess.PIPE, stderr=errors)
            stream = proc.stdout
            if stream is None:
                raise BackupError("the dump has no output stream")
            yield from iter(lambda: stream.read(CHUNK), b"")
            if proc.wait() != 0:
                errors.seek(0)
                raise BackupError("the database dump failed: " + self._error(errors.read()))

    def _error(self, raw: bytes) -> str:
        """The client error text, without the password and the option file name."""
        secrets = [self._password] if self._password else []
        if self._client_file is not None:
            secrets.append(str(self._client_file))
        return client_error(raw, secrets)

    def counts(self) -> dict[str, int]:
        query = (
            "SELECT (SELECT COUNT(*) FROM tracker.item), "
            "(SELECT COUNT(*) FROM tracker.attachment), "
            "(SELECT COUNT(*) FROM tracker.user_account)"
        )
        result = run_tool(
            ["mariadb", *self._connection(), "-N", "-B", "-e", query],
            capture_output=True,
            timeout=300,
        )
        if result.returncode != 0:
            raise BackupError("the row counts could not be read: " + self._error(result.stderr))
        items, attachments, accounts = (int(v) for v in result.stdout.split())
        return {"items": items, "attachment_rows": attachments, "accounts": accounts}

    # -- encryption and signatures ------------------------------------------------------------
    @contextmanager
    def open_encrypted(self, target: Path) -> Iterator[IO[bytes]]:
        part = target.with_name(target.name + ".part")
        recipient = self.config.secrets_dir / "backup_age_recipient"
        with part.open("wb") as sink:
            proc = start_tool(
                ["age", "-R", str(recipient)],
                stdin=subprocess.PIPE,
                stdout=sink,
                stderr=subprocess.PIPE,
            )
            if proc.stdin is None:
                raise BackupError("age has no input stream")
            try:
                yield proc.stdin
                proc.stdin.close()
            except BaseException:
                proc.kill()
                proc.wait()
                part.unlink(missing_ok=True)
                raise
            error_text = proc.stderr.read() if proc.stderr else b""
            if proc.wait() != 0:
                part.unlink(missing_ok=True)
                raise BackupError("age failed: " + _short(error_text))
            sink.flush()
            os.fsync(sink.fileno())
        os.replace(part, target)

    def sign(self, path: Path, signature: Path) -> None:
        key = self.config.secrets_dir / "backup_signing_key"
        result = run_tool(
            ["minisign", "-S", "-s", str(key), "-m", str(path), "-x", str(signature)],
            capture_output=True,
            timeout=600,
            stdin=subprocess.DEVNULL,
        )
        if result.returncode != 0:
            raise BackupError("minisign could not sign a file: " + _short(result.stderr))

    def _public(self) -> Path:
        if self._public_key is None:
            target = self.work_dir / "verify.pub"
            key = self.config.secrets_dir / "backup_signing_key"
            result = run_tool(
                ["minisign", "-R", "-s", str(key), "-p", str(target)],
                capture_output=True,
                timeout=60,
                stdin=subprocess.DEVNULL,
            )
            if result.returncode != 0:
                raise BackupError("the public key could not be derived: " + _short(result.stderr))
            self._public_key = target
        return self._public_key

    def verify(self, path: Path, signature: Path) -> bool:
        command = ["minisign", "-V", "-q", "-p", str(self._public())]
        command += ["-m", str(path), "-x", str(signature)]
        result = run_tool(command, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
        return result.returncode == 0

    def close(self) -> None:
        for path in (self._client_file, self._public_key):
            if path is not None:
                path.unlink(missing_ok=True)


def run_tool(command: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
    """Run a fixed tool (mariadb, age, minisign) with an argument list, never through a shell."""
    return subprocess.run(command, check=False, **options)  # noqa: S603  # nosec B603


def start_tool(command: list[str], **options: Any) -> subprocess.Popen[bytes]:
    """Start a fixed tool with an argument list, never through a shell."""
    return subprocess.Popen(command, **options)  # noqa: S603  # nosec B603


def _short(raw: bytes) -> str:
    """The first line of a tool's error output, cut, for ``backup.json`` and the log."""
    text = raw.decode("utf-8", errors="replace").strip().splitlines()
    return (text[0] if text else "no message")[:200]


def client_error(raw: bytes, secrets: list[str] | None = None) -> str:
    """The message of a MariaDB client's stderr, for ``backup.json`` and the log (D-04).

    The client echoes the statement between lines of dashes before the ``ERROR`` line, so the
    first line alone says nothing. Lines of dashes are dropped; ``ERROR`` lines come first when
    there are any. Every known secret value is replaced, and the text is cut at 400 characters.
    """
    text = raw.decode("utf-8", errors="replace")
    for secret in secrets or []:
        if secret:
            text = text.replace(secret, "***")
    lines = [ln.strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln and set(ln) != {"-"}]
    errors = [ln for ln in lines if "ERROR" in ln]
    return " | ".join(errors or lines)[:400] or "no message"


# -- pure decisions -----------------------------------------------------------------------------
def check_space(need: int, quota: int, used: int, free: int) -> None:
    """Raise ``BackupError`` when ``need`` bytes do not fit (SEC-092, TC-226).

    The remaining space is the quota less what the store holds, and never more than the free
    space of the file system. A need exactly equal to the remaining space fits.
    """
    remaining = min(quota - used, free)
    if need > remaining:
        raise BackupError(
            f"not enough space in the backup store: {need} bytes needed, {max(remaining, 0)} left"
        )


def space_needed(*, full: bool, attachment_total: int) -> int:
    return INCREMENTAL_NEED + (attachment_total if full else 0)


def next_label(date: datetime, existing: set[str]) -> str:
    """``YYYYMMDD``, or ``YYYYMMDD-2``, ``-3`` ... for another run on the same UTC day."""
    base = date.astimezone(UTC).strftime("%Y%m%d")
    if base not in existing:
        return base
    number = 2
    while f"{base}-{number}" in existing:
        number += 1
    return f"{base}-{number}"


def chain_is_due(base_created: datetime | None, now: datetime) -> bool:
    """A new full set starts when there is no chain or its base is at least 30 days old."""
    return base_created is None or now - base_created >= CHAIN_AGE


def new_or_changed(live: dict[str, list[int]], previous: dict[str, list[int]] | None) -> list[str]:
    """Names in ``live`` that the previous catalog lacks or lists with another size or time."""
    if previous is None:
        return sorted(live)
    return sorted(name for name, meta in live.items() if previous.get(name) != meta)


# -- the store ----------------------------------------------------------------------------------
def load_manifests(store: Path) -> list[tuple[Path, dict[str, Any]]]:
    """All readable manifests, in chain order (sequence number)."""
    found: list[tuple[Path, dict[str, Any]]] = []
    for path in store.glob("manifest-*.json"):
        try:
            data = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and isinstance(data.get("sequence"), int):
            found.append((path, data))
    return sorted(found, key=lambda pair: int(pair[1]["sequence"]))


def discard_incomplete(store: Path) -> list[str]:
    """Remove every file of a set that has no manifest, and every ``.part`` file."""
    labels = {path.name[len("manifest-") : -len(".json")] for path in store.glob("manifest-*.json")}
    removed: list[str] = []
    for path in sorted(store.iterdir()):
        if not path.is_file():
            continue
        match = SET_FILE.match(path.name)
        stray = path.name.endswith(".part") or (match is not None and match.group(2) not in labels)
        if stray:
            path.unlink()
            removed.append(path.name)
    return removed


def store_usage(store: Path) -> int:
    return sum(p.stat().st_size for p in store.iterdir() if p.is_file())


def scan_attachments(root: Path) -> dict[str, list[int]]:
    """The live attachment files: ``aa/<uuid>.<ext>`` to ``[size, mtime_ns]`` (not ``incoming``)."""
    live: dict[str, list[int]] = {}
    if not root.is_dir():
        return live
    for directory in sorted(root.iterdir()):
        if not directory.is_dir() or directory.name == "incoming":
            continue
        for path in sorted(directory.iterdir()):
            name = f"{directory.name}/{path.name}"
            if path.is_file() and ATTACHMENT_NAME.match(name):
                stat = path.stat()
                live[name] = [stat.st_size, stat.st_mtime_ns]
    return live


def verify_manifest_files(
    store: Path, manifest_path: Path, manifest: dict[str, Any], tools: Tools
) -> bool:
    """True when the manifest and every file it lists exist, match their sha256 and verify."""
    if not tools.verify(manifest_path, sig_path(manifest_path)):
        return False
    for entry in manifest["files"]:
        path = store / str(entry["name"])
        if not path.is_file() or path.stat().st_size != entry["size"]:
            return False
        if sha256_of(path) != entry["sha256"] or not tools.verify(path, sig_path(path)):
            return False
    return True


def apply_retention(store: Path, tools: Tools, now: datetime) -> list[str]:
    """Delete what the retention rules allow (SEC-066, AD-15, TC-175).

    A set older than 30 days loses its dump and its ledger copy. Its manifest, catalog and
    attachment files stay while the attachment chain it belongs to is still needed: a chain is
    removed only when a newer chain exists whose base is at least 30 days old and whose full set
    has been read back and verified, so every day of the last 30 stays restorable and no chain
    is ever cut.
    """
    cutoff = now - RETENTION
    manifests = load_manifests(store)
    bases = {m["chain_base"]: (p, m) for p, m in manifests if m["label"] == m["chain_base"]}
    ordered = sorted(bases.values(), key=lambda pair: str(pair[1]["created"]))
    removable: set[str] = set()
    for index, (_, older) in enumerate(ordered):
        for newer_path, newer in ordered[index + 1 :]:
            old_enough = parse_time(newer["created"]) <= now - CHAIN_AGE
            if old_enough and verify_manifest_files(store, newer_path, newer, tools):
                removable.add(str(older["chain_base"]))
                break
    removed: list[str] = []
    for path, manifest in manifests:
        if parse_time(manifest["created"]) >= cutoff:
            continue  # not older than 30 days
        drop_all = str(manifest["chain_base"]) in removable
        names = [
            str(e["name"]) for e in manifest["files"] if drop_all or e["role"] in ("db", "ledger")
        ]
        if drop_all:
            names += [path.name]
        for name in names:
            for target in (store / name, sig_path(store / name)):
                if target.exists():
                    target.unlink()
                    removed.append(target.name)
    return removed


# -- status -------------------------------------------------------------------------------------
def read_status(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_status(path: Path, data: dict[str, Any]) -> None:
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(part, path)


def is_stale(status: dict[str, Any], now: datetime) -> bool:
    """True when the last success is missing or more than 26 hours old (ADR-009, ADR-014)."""
    last = status.get("last_success")
    if status.get("result") != "success" or not isinstance(last, str):
        return True
    try:
        return now - parse_time(last) > STALE_AFTER
    except ValueError:
        return True


# -- one run ------------------------------------------------------------------------------------
def _write_plain(path: Path, data: bytes, tools: Tools) -> None:
    part = path.with_name(path.name + ".part")
    with part.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(part, path)
    tools.sign(path, sig_path(path))


def _entry(store: Path, name: str, role: str) -> dict[str, Any]:
    path = store / name
    return {"name": name, "role": role, "size": path.stat().st_size, "sha256": sha256_of(path)}


def run_backup(config: Config, tools: Tools, now: datetime, trigger: str) -> dict[str, Any]:
    """One backup night. Returns the counts and the manifest sha256 for ``backup.json``."""
    store = config.store
    discard_incomplete(store)
    manifests = load_manifests(store)
    last_path, last = manifests[-1] if manifests else (None, None)
    previous_catalog: dict[str, list[int]] | None = None
    base_created: datetime | None = None
    if last_path is not None and last is not None:
        if not tools.verify(last_path, sig_path(last_path)):
            raise BackupError("the signature of the latest manifest does not verify; stopped")
        catalog_entry = next((e for e in last["files"] if e["role"] == "catalog"), None)
        if catalog_entry is not None:
            catalog_path = store / str(catalog_entry["name"])
            if catalog_path.is_file():
                if sha256_of(catalog_path) != catalog_entry["sha256"]:
                    raise BackupError("the catalog does not match the latest manifest; stopped")
                previous_catalog = json.loads(catalog_path.read_text("utf-8"))["files"]
        base = next((m for _, m in manifests if m["label"] == last["chain_base"]), None)
        base_created = parse_time(base["created"]) if base else None

    live = scan_attachments(config.attachment_root)
    full = previous_catalog is None or chain_is_due(base_created, now)
    need = space_needed(full=full, attachment_total=sum(meta[0] for meta in live.values()))
    check_space(need, config.quota_bytes, store_usage(store), shutil.disk_usage(store).free)

    label = next_label(now, {str(m["label"]) for _, m in manifests})
    sequence = int(last["sequence"]) + 1 if last else 1
    chain_base = label if full else str(last["chain_base"])  # type: ignore[index]
    names: list[tuple[str, str]] = []

    db_name = f"db-{label}.sql.gz.age"
    with (
        tools.open_encrypted(store / db_name) as encrypted,
        gzip.GzipFile(fileobj=encrypted, mode="wb") as zipped,
    ):
        for chunk in tools.dump():
            zipped.write(chunk)
    tools.sign(store / db_name, sig_path(store / db_name))
    names.append((db_name, "db"))
    counts = tools.counts()

    changed = new_or_changed(live, None if full else previous_catalog)
    att_name = f"att-{label}-{'full' if full else 'inc'}.tar.age"
    with (
        tools.open_encrypted(store / att_name) as encrypted,
        tarfile.open(fileobj=encrypted, mode="w|") as archive,
    ):
        for name in changed:
            archive.add(config.attachment_root / name, arcname=name, recursive=False)
    tools.sign(store / att_name, sig_path(store / att_name))
    names.append((att_name, "attachments"))

    if config.ledger_file.is_file():
        ledger_name = f"ledger-{label}.jsonl.age"
        with tools.open_encrypted(store / ledger_name) as encrypted:
            encrypted.write(config.ledger_file.read_bytes())
        tools.sign(store / ledger_name, sig_path(store / ledger_name))
        names.append((ledger_name, "ledger"))

    catalog_name = f"catalog-{label}.json"
    catalog = {"label": label, "files": live}
    _write_plain(store / catalog_name, json.dumps(catalog, sort_keys=True).encode("utf-8"), tools)
    names.append((catalog_name, "catalog"))

    manifest = {
        "format": MANIFEST_FORMAT,
        "label": label,
        "created": iso(now),
        "trigger": trigger,
        "sequence": sequence,
        "kind": "full" if full else "incremental",
        "chain_base": chain_base,
        "previous_manifest_sha256": sha256_of(last_path) if last_path else None,
        "counts": {**counts, "attachment_files": len(live)},
        "files": [_entry(store, name, role) for name, role in names],
    }
    manifest_path = store / f"manifest-{label}.json"
    part = manifest_path.with_name(manifest_path.name + ".part")
    part.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tools.sign(part, sig_path(manifest_path))  # the signature covers the content, not the name
    os.replace(part, manifest_path)  # last: the night counts from this moment

    removed = apply_retention(store, tools, now)
    return {
        "counts": manifest["counts"],
        "manifest_sha256": sha256_of(manifest_path),
        "label": label,
        "kind": manifest["kind"],
        "removed_files": len(removed),
    }


if sys.platform == "win32":

    @contextmanager
    def single_run(lock_file: Path) -> Iterator[bool]:
        """No lock: the job runs in a Linux container; this branch keeps the tests simple."""
        yield True

else:
    import fcntl

    @contextmanager
    def single_run(lock_file: Path) -> Iterator[bool]:
        """Hold an exclusive lock for the run; yields False when another run holds it."""
        with lock_file.open("a+") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                yield False
                return
            try:
                yield True
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)


def execute(config: Config, tools: Tools, now: datetime, *, trigger: str, if_stale: bool) -> int:
    """Run the job once and write ``backup.json``. Returns the process exit status."""
    previous = read_status(config.status_file)
    if if_stale and not is_stale(previous, now):
        sys.stdout.write("backup: the last success is recent; no catch-up needed\n")
        return 0
    last_success = previous.get("last_success")
    try:
        outcome = run_backup(config, tools, now, trigger)
    except BackupError as exc:
        message = str(exc)
    except Exception:  # recorded, never silent; the details stay in the log
        sys.stderr.write("backup: unexpected failure\n")
        traceback.print_exc()
        message = "the backup failed unexpectedly; see the log"
    else:
        write_status(
            config.status_file,
            {
                "format": 1,
                "time": iso(now),
                "result": "success",
                "last_success": iso(now),
                "counts": outcome["counts"],
                "manifest_sha256": outcome["manifest_sha256"],
                "label": outcome["label"],
                "kind": outcome["kind"],
            },
        )
        sys.stdout.write(f"backup: {outcome['kind']} set {outcome['label']} written\n")
        return 0
    sys.stderr.write(f"backup: FAILED: {message}\n")
    write_status(
        config.status_file,
        {
            "format": 1,
            "time": iso(now),
            "result": "failure",
            "last_success": last_success if isinstance(last_success, str) else None,
            "message": message,
        },
    )
    return 1


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="backup_job.py")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="write one backup set (API-042)")
    run.add_argument("--on-demand", action="store_true", help="a run started by the operator")
    run.add_argument("--if-stale", action="store_true", help="only if the last success is old")
    args = parser.parse_args(argv[1:])

    os.umask(0o027)
    config = Config.from_environment()
    trigger = "on-demand" if args.on_demand else ("catch-up" if args.if_stale else "scheduled")
    with single_run(config.lock_file) as free:
        if not free:
            sys.stderr.write("backup: another run is active\n")
            return 1
        with tempfile.TemporaryDirectory(prefix="backup-") as work:
            tools = RealTools(config, Path(work))
            try:
                return execute(
                    config, tools, datetime.now(UTC), trigger=trigger, if_stale=args.if_stale
                )
            finally:
                tools.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
