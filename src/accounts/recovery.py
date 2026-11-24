"""Recovery codes (MOD-004, ADR-002, SEC-011, SEC-012, SEC-089).

Ten codes of 16 characters from a 32-character alphabet (80 bits, random, so a fast keyed hash is
safe). Only HMAC-SHA256 values under ``recovery_code_key`` are stored. A check computes one HMAC
per configured key (the current key and, during a rotation, the previous one: at most two) and
makes one conditional ``UPDATE`` that marks an unused row as used, so the same code cannot be used
twice, not even by two requests at once.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime
from typing import Final

from django.conf import settings

from accounts.codes import normalise_code
from accounts.models import RecoveryCode, User

ALPHABET: Final = "abcdefghijklmnopqrstuvwxyz234567"
CODE_LENGTH: Final = 16  # 16 x 5 bits = 80 bits
CODE_COUNT: Final = 10
GROUP: Final = 4


def keys() -> list[str]:
    """The current key and the fallback key, if any (at most two, SEC-089)."""
    return [str(key) for key in settings.TRACKER_RECOVERY_KEYS][:2]


def compute_hmac(key: str, code: str) -> bytes:
    """HMAC-SHA256 of a normalised code. The only place a recovery HMAC is computed."""
    return hmac.new(key.encode("utf-8"), code.encode("utf-8"), hashlib.sha256).digest()


def generate_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))


def display(code: str) -> str:
    """The code in groups of four with hyphens, as shown once to the user."""
    return "-".join(code[i : i + GROUP] for i in range(0, len(code), GROUP))


def issue(user: User) -> list[str]:
    """Replace the user's recovery codes by ``CODE_COUNT`` new ones; return them for display."""
    RecoveryCode.objects.filter(user_id=user.pk).delete()
    key = keys()[0]
    codes = [generate_code() for _ in range(CODE_COUNT)]
    RecoveryCode.objects.bulk_create(
        [RecoveryCode(user=user, code_hmac=compute_hmac(key, code)) for code in codes]
    )
    return [display(code) for code in codes]


def verify_and_use(user: User, value: str, now: datetime) -> bool:
    """True when ``value`` is an unused code of ``user``; the code is marked used."""
    code = normalise_code(value)
    digests = [compute_hmac(key, code) for key in keys()]
    used = RecoveryCode.objects.filter(
        user_id=user.pk, code_hmac__in=digests, used_at__isnull=True
    ).update(used_at=now)
    return bool(used == 1)
