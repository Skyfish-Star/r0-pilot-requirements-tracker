"""Phase 5 network tests of the breached-password check (batch 4).

TC-007 calls the live Pwned Passwords range API (ADR-012) from the CI runner: it sends only the
five-character SHA-1 prefix of a well-known test password and nothing else. Under SD-20 a sample
that is no longer in the dataset is swapped for another password that is, and the swap is recorded
in the test result (``record_property`` and the test output). TC-235 reads what the app sends: a
local TLS server named ``api.pwnedpasswords.com`` (a throw-away certificate made here) records the
TLS server name and the request, and the test checks them.

Both carry the ``network`` marker: they run only where ``TRACKER_NETWORK_TESTS=1`` (the checks job
of the CI workflow) and need MariaDB for the account (CD-01). Every value is generated.
"""

from __future__ import annotations

import hashlib
import http.client
import secrets
import socket
import ssl
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from accounts import passwords
from accounts_support import make_user, new_password, shared_password, signed_in_client, text

pytestmark = [
    pytest.mark.network,
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
    pytest.mark.urls("urls_accounts"),
]

HOST = "api.pwnedpasswords.com"
SAMPLES = ["Password12345", "password1234", "123456789012", "1q2w3e4r5t6y", "qwertyuiop123"]
# Spare passwords of at least 12 characters, used only when a sample has left the dataset (SD-20).
SPARES = [
    "password123456",
    "letmein123456",
    "iloveyou1234",
    "qwerty123456",
    "welcome12345",
    "admin1234567",
    "1234567890123",
    "abc123456789",
    "football1234",
    "monkey123456",
]
PATH = "/account/password"


def sha1_of(password: str) -> str:
    # The range API is keyed by SHA-1: a lookup key, not a credential hash.
    digest = hashlib.sha1(
        password.encode("utf-8"), usedforsecurity=False
    )  # nosemgrep: python.lang.security.insecure-hash-algorithms.insecure-hash-algorithm-sha1
    return digest.hexdigest().upper()


def in_dataset(password: str) -> bool:
    """Ask the live range API (prefix only, padded) whether the password is in the dataset."""
    digest = sha1_of(password)
    prefix, suffix = digest[:5], digest[5:]
    connection = http.client.HTTPSConnection(HOST, timeout=15)
    try:
        connection.request(
            "GET",
            f"/range/{prefix}",
            headers={"Add-Padding": "true", "User-Agent": "tracker-test"},
        )
        response = connection.getresponse()
        assert response.status == 200, f"the range API answered {response.status}"
        body = response.read().decode("ascii")
    finally:
        connection.close()
    for line in body.splitlines():
        candidate, _, count = line.strip().partition(":")
        if candidate.upper() == suffix and count.strip() not in ("", "0"):
            return True
    return False


def change(client: Any, current: str, new: str) -> Any:
    return client.post(
        PATH, {"current_password": current, "new_password": new, "new_password2": new}
    )


# --- TC-007 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-007")
def test_the_five_known_passwords_are_in_the_range_api_and_refused(
    monkeypatch: pytest.MonkeyPatch, record_property: Any
) -> None:
    # The suite replaces the connection class so that no test calls the real service by accident;
    # this test is the one that does, so it puts the real class back.
    monkeypatch.setattr(passwords, "HTTPSConnection", http.client.HTTPSConnection)
    swaps: list[str] = []
    spares = iter(SPARES)
    chosen: list[str] = []
    for sample in SAMPLES:  # step 1: every sample is in the dataset, or is swapped and recorded
        if in_dataset(sample):
            chosen.append(sample)
            continue
        replacement = next(spare for spare in spares if in_dataset(spare))
        swaps.append(f"{sample!r} is not in the dataset, replaced by {replacement!r}")
        chosen.append(replacement)
    record_property("swapped_samples", "; ".join(swaps) if swaps else "none")
    print("TC-007 swaps:", swaps or "none")  # noqa: T201 - the swap is part of the test result
    assert len(set(chosen)) == 5

    rep = make_user("Reporter", prefix="rep")
    before = rep.password
    client = signed_in_client(rep)
    for password in chosen:  # step 2: each one is refused as breached
        response = change(client, shared_password(), password)
        assert response.status_code == 200, password
        assert text("msg.pw_breached") in response.content.decode(), password
        rep.refresh_from_db()
        assert rep.password == before, password
    fresh = secrets.token_urlsafe(18)  # step 3: 24 characters, never seen in a breach
    assert len(fresh) == 24
    accepted = change(client, shared_password(), fresh)
    assert accepted.status_code == 302
    rep.refresh_from_db()
    assert rep.password != before


# --- TC-235 ------------------------------------------------------------------------------------


def make_certificate(directory: Path) -> tuple[Path, Path]:
    """A throw-away certificate for the range API host name (generated, never reused)."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, HOST)])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(HOST)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_path, key_path = directory / "stub.pem", directory / "stub.key"
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return cert_path, key_path


class TlsStub:
    """A TLS server that records the server name of each handshake and each request it reads."""

    def __init__(self, cert: Path, key: Path) -> None:
        self.names: list[str | None] = []
        self.requests: list[bytes] = []
        self._context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._context.load_cert_chain(cert, key)
        self._context.sni_callback = self._sni  # type: ignore[assignment]
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(5)
        self._listener.settimeout(0.2)
        self.port = int(self._listener.getsockname()[1])
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _sni(self, _socket: Any, name: str | None, _context: Any) -> None:
        self.names.append(name)

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                raw, _ = self._listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            try:
                with self._context.wrap_socket(raw, server_side=True) as conn:
                    conn.settimeout(5)
                    data = b""
                    while b"\r\n\r\n" not in data:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                    if data:
                        self.requests.append(data)
                        body = b"0018A45C4D1DEF81644B54AB7F969B88D65:0\r\n"  # a padded entry
                        conn.sendall(
                            b"HTTP/1.1 200 OK\r\nContent-Length: "
                            + str(len(body)).encode()
                            + b"\r\nConnection: close\r\n\r\n"
                            + body
                        )
            except (OSError, ssl.SSLError):
                continue

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(5)
        self._listener.close()


def local_connection(port: int, cafile: Path) -> type[http.client.HTTPSConnection]:
    """The app's connection class, aimed at the stub. The host name stays the real one, so the
    TLS server name and the Host header are what the app would send to the range API."""

    class Local(http.client.HTTPSConnection):
        def __init__(self, host: str, **kwargs: Any) -> None:
            kwargs["context"] = ssl.create_default_context(cafile=str(cafile))
            super().__init__(host, **kwargs)

        def connect(self) -> None:
            sock = socket.create_connection(("127.0.0.1", port), timeout=self.timeout)
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)  # type: ignore[attr-defined]

    return Local


@pytest.mark.tc("TC-235")
def test_the_breach_check_sends_only_the_hash_prefix(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cert, key = make_certificate(tmp_path)
    stub = TlsStub(cert, key)
    try:
        monkeypatch.setattr(passwords, "HTTPSConnection", local_connection(stub.port, cert))
        rep = make_user("Reporter", prefix="rep")
        client = signed_in_client(rep)
        known = new_password()
        response = change(client, shared_password(), known)
        assert response.status_code == 302  # the stub's answer has no hit: the password is accepted
    finally:
        stub.stop()

    assert len(stub.requests) == 1  # exactly one request arrives
    assert stub.names == [HOST]  # the TLS server name is the range API host
    raw = stub.requests[0].decode("latin-1")
    head, _, _ = raw.partition("\r\n\r\n")
    request_line, *header_lines = head.split("\r\n")
    digest = sha1_of(known)
    assert request_line == f"GET /range/{digest[:5]} HTTP/1.1"
    headers = {
        line.partition(":")[0].strip().lower(): line.partition(":")[2].strip()
        for line in header_lines
    }
    assert headers["host"] == HOST and headers["add-padding"] == "true"
    assert "cookie" not in headers and "authorization" not in headers
    assert "proxy-authorization" not in headers and "x-forwarded-for" not in headers
    # Nothing else of the password leaves the app: not the rest of the hash, not the password in
    # any form, not the account.
    lowered = raw.lower()
    for secret in (digest[5:], known, rep.login_name):
        assert secret.lower() not in lowered, secret
