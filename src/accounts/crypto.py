"""Encryption of the TOTP secrets (MOD-004, ADR-002, ADR-007, SEC-052).

Fernet tokens from ``cryptography``. ``MultiFernet`` encrypts with the first key and decrypts with
any configured key, so a key rotation (``rotate_totp_keys``, INC-12) can run while old tokens
still verify. The keys come from ``settings.TRACKER_ENCRYPTION_KEYS`` (read from secret files).
"""

from __future__ import annotations

from cryptography.fernet import Fernet, MultiFernet
from django.conf import settings


def _fernet() -> MultiFernet:
    return MultiFernet([Fernet(key) for key in settings.TRACKER_ENCRYPTION_KEYS])


def encrypt(plain: str) -> bytes:
    """Return the Fernet token of ``plain`` (fits VARBINARY(255) for a 32-character secret)."""
    return _fernet().encrypt(plain.encode("ascii"))


def decrypt(token: bytes | memoryview) -> str:
    """Return the plain text of a token; raises ``cryptography.fernet.InvalidToken``."""
    return _fernet().decrypt(bytes(token)).decode("ascii")
