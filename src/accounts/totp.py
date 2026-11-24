"""TOTP: secrets, verification, enrolment helpers and the QR code (MOD-004, ADR-002).

``verify`` is a pure function (frozen clock in tests): 30-second steps, a window of the current
step plus or minus one, and a replay guard that accepts a step only when it is later than the last
accepted one (SEC-010). Storing the accepted step is the caller's one conditional ``UPDATE``
(``accept_step``), so two requests with the same code cannot both succeed.

The QR code is built from the module matrix of segno and written by the template as an inline
``<svg>`` with presentation attributes only (no ``class``, no ``style``, no script, no ``data:``
image, DC-003, SEC-034). The ``d`` attribute holds digits and path letters only and goes through
the template's auto-escaping, so no output is marked safe.
"""

from __future__ import annotations

import hmac
from dataclasses import dataclass
from typing import Final

import pyotp
import segno
from django.db.models import Q

from accounts.codes import is_totp_code
from accounts.models import User

STEP_SECONDS: Final = 30
WINDOW: Final = 1
ISSUER: Final = "Requirements Tracker"
QR_BORDER: Final = 4  # quiet zone in modules (the QR standard asks for four)
QR_SCALE: Final = 5  # pixels per module in the width and height attributes


def new_secret() -> str:
    """A random base32 secret of 160 bits (pyotp)."""
    return pyotp.random_base32()


def provisioning_uri(secret: str, login_name: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=login_name, issuer_name=ISSUER)


def step_at(now: float) -> int:
    """The TOTP time step of an epoch time in seconds."""
    return int(now // STEP_SECONDS)


def verify(secret: str, code: str, now: float, last_step: int | None) -> int | None:
    """Return the matching step, or None.

    ``code`` is a normalised value. The three steps of the window are always all computed, then
    the highest matching step later than ``last_step`` wins (a code of an earlier or the same
    step is a replay and is refused).
    """
    if not is_totp_code(code):
        return None
    totp = pyotp.TOTP(secret)
    current = step_at(now)
    matched: int | None = None
    for step in range(current - WINDOW, current + WINDOW + 1):
        if hmac.compare_digest(totp.generate_otp(step), code) and (
            last_step is None or step > last_step
        ):
            matched = step
    return matched


def accept_step(user: User, step: int) -> bool:
    """Store ``step`` as the last accepted one; False when another request got there first."""
    changed = (
        User.objects.filter(pk=user.pk)
        .filter(Q(last_totp_step__isnull=True) | Q(last_totp_step__lt=step))
        .update(last_totp_step=step)
    )
    return bool(changed == 1)


@dataclass(frozen=True)
class QrSvg:
    """What the template needs for the inline SVG: sizes in pixels and modules, and the path."""

    size: int
    modules: int
    path: str


def qr_svg(uri: str) -> QrSvg:
    """The QR code of ``uri`` as sizes and one path of dark runs (``M x,y h n v1 h -n z``)."""
    matrix = segno.make(uri, error="m", micro=False).matrix
    width = len(matrix)
    runs: list[str] = []
    for row_index, row in enumerate(matrix):
        column = 0
        while column < width:
            if not row[column]:
                column += 1
                continue
            start = column
            while column < width and row[column]:
                column += 1
            length = column - start
            runs.append(f"M{start + QR_BORDER},{row_index + QR_BORDER}h{length}v1h-{length}z")
    modules = width + 2 * QR_BORDER
    return QrSvg(size=modules * QR_SCALE, modules=modules, path="".join(runs))


def group(secret: str) -> str:
    """The secret in groups of four for reading aloud or typing (SCR-004)."""
    return " ".join(secret[i : i + 4] for i in range(0, len(secret), 4))
