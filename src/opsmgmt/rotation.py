"""Re-encryption of one stored TOTP secret under the primary key (API-037, SEC-052, ADR-007).

Pure: no database. ``keys`` is ``settings.TRACKER_ENCRYPTION_KEYS``, newest first (the new primary
key, then the previous one during the rotation).
"""

from __future__ import annotations

from collections.abc import Sequence

from cryptography.fernet import Fernet, InvalidToken, MultiFernet


def reencrypt(token: bytes, keys: Sequence[str]) -> bytes | None:
    """The token re-encrypted under the primary key, or None if it already uses that key.

    Raises ``InvalidToken`` if no configured key opens the token, or if the new token does not
    open under the primary key alone with the same plain text (so a bad result is never returned).
    """
    primary = Fernet(keys[0])
    try:
        primary.decrypt(token)
    except InvalidToken:
        pass
    else:
        return None
    every = MultiFernet([Fernet(key) for key in keys])
    plain = every.decrypt(token)
    fresh = every.rotate(token)
    if primary.decrypt(fresh) != plain:
        raise InvalidToken
    return fresh
