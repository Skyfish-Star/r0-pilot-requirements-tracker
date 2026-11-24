"""The one ``code`` field of the login code step (API-004, SCR-002, SEC-089).

Spaces and hyphens are removed and the case is folded; exactly six ASCII digits is a TOTP code and
anything else is a recovery code. Pure functions: the routing decides which check runs, so a
six-digit value never costs an HMAC and a recovery value costs at most two.
"""

from __future__ import annotations

from typing import Final

CODE_MAX_LENGTH: Final = 128
TOTP_DIGITS: Final = 6


def normalise_code(value: str) -> str:
    """Remove spaces and hyphens, then fold the case."""
    return value.replace(" ", "").replace("-", "").casefold()


def is_totp_code(code: str) -> bool:
    """True for exactly six ASCII digits (a normalised value)."""
    return len(code) == TOTP_DIGITS and code.isascii() and code.isdigit()
