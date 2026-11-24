"""The socket protocol between the app and the image worker (API-044, MOD-008, SEC-087).

Request: a 4-byte big-endian length (at most 10,000,000) and that many bytes. A request of length
0 is the health ping.

Reply: a 4-byte big-endian length (at most 12,000,000), one byte of code, and ``length`` bytes.
Codes 1 to 4 are the formats (PNG, JPEG, WebP, GIF) and carry the re-encoded image. The error
codes carry no bytes. The design fixes the shape (length, integer code, bytes); the width of the
fields and the two error code values are this module's choice (build report, Deviations).

The return path is untrusted (TM-019): the app's client checks the announced length, the code and
``has_magic`` before it keeps a byte.
"""

from __future__ import annotations

import struct
from typing import Final

MAX_REQUEST: Final = 10_000_000
MAX_REPLY: Final = 12_000_000

FORMAT_PNG: Final = 1
FORMAT_JPEG: Final = 2
FORMAT_WEBP: Final = 3
FORMAT_GIF: Final = 4
FORMAT_CODES: Final = (FORMAT_PNG, FORMAT_JPEG, FORMAT_WEBP, FORMAT_GIF)

CODE_OK: Final = 0  # the answer to a health ping
ERROR_BUSY: Final = 10  # both job slots are taken
ERROR_DECODE: Final = 11  # not an allowed image, a limit was hit, or the job died

REQUEST_HEADER: Final = struct.Struct(">I")
REPLY_HEADER: Final = struct.Struct(">IB")

_PNG: Final = b"\x89PNG\r\n\x1a\n"


def has_magic(code: int, data: bytes) -> bool:
    """True when ``data`` starts with the magic number of the format ``code``."""
    if code == FORMAT_PNG:
        return data.startswith(_PNG)
    if code == FORMAT_JPEG:
        return data.startswith(b"\xff\xd8\xff")
    if code == FORMAT_WEBP:
        return data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if code == FORMAT_GIF:
        return data[:6] in (b"GIF87a", b"GIF89a")
    return False


def request_frame(data: bytes) -> bytes:
    """The bytes of one request; the caller keeps ``data`` within ``MAX_REQUEST``."""
    if len(data) > MAX_REQUEST:
        raise ValueError("request too long")
    return REQUEST_HEADER.pack(len(data)) + data


def reply_frame(code: int, data: bytes = b"") -> bytes:
    """The bytes of one reply."""
    if len(data) > MAX_REPLY:
        raise ValueError("reply too long")
    return REPLY_HEADER.pack(len(data), code) + data
