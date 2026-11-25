"""Password rules, hashing and the breached-password check (MOD-004, ADR-002, ADR-012).

Rules (SEC-001): 12 to 128 characters after Unicode NFKC, no composition rules. The breached
check (SEC-002) uses the Pwned Passwords range API: only the first five hex characters of the
SHA-1 leave the process (k-anonymity), the URL is a fixed constant, TLS is verified, the call
has a 3 second timeout and the check fails closed (a service that cannot be reached refuses the
change).

Every hash and every verify of the web process runs inside ``hash_slot()`` (SEC-088). The
caller decides where the slot starts; the functions here take it themselves, so none can be
forgotten.
"""

from __future__ import annotations

import hashlib
import secrets
import ssl
import string
import unicodedata
from http.client import HTTPException, HTTPSConnection
from typing import Final

from django.contrib.auth.hashers import get_hasher
from django.core.exceptions import ValidationError

from accounts.slots import hash_slot

MIN_LENGTH: Final = 12
MAX_LENGTH: Final = 128

TEMP_PASSWORD_LENGTH: Final = 16
TEMP_PASSWORD_ALPHABET: Final = string.ascii_letters + string.digits  # 62 characters

BREACH_HOST: Final = "api.pwnedpasswords.com"
BREACH_PATH: Final = "/range/"
BREACH_TIMEOUT_SECONDS: Final = 3
_BREACH_MAX_BYTES: Final = 2_000_000

# A fixed Argon2id hash of a random value nobody holds, made with the parameters of
# ``TrackerArgon2PasswordHasher``. A login for an unknown, locked, disabled or expired account
# verifies against it, so every attempt costs exactly one verification (SEC-006, SEC-075).
DUMMY_HASH: Final = (
    "argon2$argon2id$v=19$m=65536,t=3,p=1$"
    "RGthMnd0TDh6MHFkMGZzcVFSWE5LSw$KbYdH3dY88zYXaiZL/Hv9WLwp6fqqesNbzQBbWPxNwM"
)


class BreachCheckUnavailable(Exception):
    """The range API could not be reached or answered badly (fail closed, ADR-012)."""


def generate_temp_password() -> str:
    """A temporary password: 16 characters from 62, drawn with ``secrets`` (about 95 bits).

    Used by the Admin screens and the operator commands (REQ-063, SEC-013); it is shown once and
    stored only as an Argon2id hash.
    """
    return "".join(secrets.choice(TEMP_PASSWORD_ALPHABET) for _ in range(TEMP_PASSWORD_LENGTH))


def normalise(password: str) -> str:
    """Unicode NFKC, applied before hashing, verifying and length checks (ADR-002)."""
    return unicodedata.normalize("NFKC", password)


def check_length(password: str) -> None:
    """Raise ``ValidationError`` (code ``pw_length``) unless 12 to 128 characters (SEC-001)."""
    if not MIN_LENGTH <= len(password) <= MAX_LENGTH:
        raise ValidationError("length", code="pw_length")


def hash_password(password: str) -> str:
    """Return the Argon2id encoded hash of the NFKC-normalised password (one slot)."""
    hasher = get_hasher("default")
    with hash_slot():
        return str(hasher.encode(normalise(password), hasher.salt()))


def verify_password(password: str, encoded: str | None) -> tuple[bool, str | None]:
    """Verify ``password`` and return ``(ok, upgraded_hash)`` (always exactly one verification).

    ``encoded`` of None (no usable hash) or a hash of another algorithm is verified against the
    dummy hash and the answer is False, so the work is the same. ``upgraded_hash`` is a new hash
    when the stored one uses older parameters and the password is right (``must_update``), else
    None. Raises ``SlotsBusy`` when both slots are taken.
    """
    hasher = get_hasher("default")
    usable = encoded is not None and encoded.startswith(f"{hasher.algorithm}$")
    target = encoded if usable and encoded is not None else DUMMY_HASH
    with hash_slot():
        ok = bool(hasher.verify(normalise(password), target)) and usable
        upgraded: str | None = None
        if ok and encoded is not None and hasher.must_update(encoded):
            upgraded = str(hasher.encode(normalise(password), hasher.salt()))
    return ok, upgraded


def _fetch_range(prefix: str) -> str:
    """The one network call: GET the range for a five-character SHA-1 prefix.

    ``Add-Padding`` makes the answer the same size whatever the prefix. No cookie, no user data.
    Tests replace this function; they never reach the real service.
    """
    connection = HTTPSConnection(
        BREACH_HOST, timeout=BREACH_TIMEOUT_SECONDS, context=ssl.create_default_context()
    )
    try:
        connection.request(
            "GET",
            BREACH_PATH + prefix,
            headers={"Add-Padding": "true", "User-Agent": "requirements-tracker"},
        )
        response = connection.getresponse()
        if response.status != 200:
            raise BreachCheckUnavailable
        return response.read(_BREACH_MAX_BYTES).decode("ascii")
    except (OSError, HTTPException, UnicodeDecodeError) as error:
        raise BreachCheckUnavailable from error
    finally:
        connection.close()


class BreachedPasswordValidator:
    """Refuse a password found in the Pwned Passwords dataset (SEC-002)."""

    def validate(self, password: str) -> None:
        """Raise ``ValidationError`` (``pw_breached``) or ``BreachCheckUnavailable``."""
        # The Pwned Passwords range API is keyed by SHA-1; this is a lookup key, not a credential
        # hash (the stored hash is Argon2id). The marker names the one semgrep rule it silences.
        digest = hashlib.sha1(  # noqa: E501  # nosemgrep: python.lang.security.insecure-hash-algorithms.insecure-hash-algorithm-sha1
            normalise(password).encode("utf-8"), usedforsecurity=False
        )
        full = digest.hexdigest().upper()
        prefix, suffix = full[:5], full[5:]
        body = _fetch_range(prefix)
        for line in body.splitlines():
            candidate, _, count = line.strip().partition(":")
            # A padded entry has a count of 0 and is not a real hit.
            if candidate.upper() == suffix and count.strip() not in ("", "0"):
                raise ValidationError("breached", code="pw_breached")
