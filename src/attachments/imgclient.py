"""The app's client of the image worker (MOD-007, API-044, SEC-087, ADR-015 "The return path is
untrusted").

``process(data)`` sends the upload to the worker over the Unix socket and returns the re-encoded
image. The app has no Pillow and the worker may be compromised, so nothing it sends is trusted:
the announced length is checked against 12,000,000 before a byte of the body is read, the format
comes from an integer code that must be one of the four allowed ones, the body must start with the
magic number of that format and be exactly as long as announced, and any violation closes the
connection. The file extension and the content type are never taken from the worker.

Outcomes: ``Processed`` for an image; ``DecodeFailed`` when the worker refused it (not an allowed
image, or a limit was hit; the app answers 400 with the type message); ``WorkerBusy`` when both
worker slots are taken; ``WorkerDown`` for a missing or dead socket, a timeout or a reply that
ends early; ``ProtocolViolation`` for a reply that breaks the rules above. The last three are a
503 for the user (``msg.upload_down``) and nothing is stored.
"""

from __future__ import annotations

import socket
from dataclasses import dataclass
from typing import Final

from django.conf import settings

from imgworker import protocol

CONNECT_TIMEOUT_SECONDS: Final = 2.0
# The worker kills a job after 10 seconds; a little more covers the transfer of both messages.
REPLY_TIMEOUT_SECONDS: Final = 15.0


class WorkerError(Exception):
    """Base of the outcomes that are not an image."""


class DecodeFailed(WorkerError):  # noqa: N818 - a signal, not an error type
    """The worker refused the file."""


class WorkerBusy(WorkerError):
    """Both worker slots are taken."""


class WorkerDown(WorkerError):
    """No worker answered: missing socket, refused connection, timeout, early end."""


class ProtocolViolation(WorkerError):
    """The reply broke a rule of the return path (length, code, magic number)."""


@dataclass(frozen=True)
class Processed:
    format_code: int
    data: bytes


def _receive(conn: socket.socket, size: int) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining:
        try:
            chunk = conn.recv(min(remaining, 1 << 20))
        except OSError as error:  # includes the timeout
            raise WorkerDown from error
        if not chunk:
            raise WorkerDown
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def exchange(conn: socket.socket, data: bytes) -> Processed:
    """Run one request and reply on a connected socket and check the reply."""
    if not 0 < len(data) <= protocol.MAX_REQUEST:
        raise ValueError("a request is 1 to 10,000,000 bytes")
    try:
        conn.sendall(protocol.request_frame(data))
    except OSError as error:
        raise WorkerDown from error
    length, code = protocol.REPLY_HEADER.unpack(_receive(conn, protocol.REPLY_HEADER.size))
    if length > protocol.MAX_REPLY:
        raise ProtocolViolation
    if code == protocol.ERROR_BUSY or code == protocol.ERROR_DECODE:
        if length != 0:
            raise ProtocolViolation
        raise WorkerBusy if code == protocol.ERROR_BUSY else DecodeFailed
    if code not in protocol.FORMAT_CODES or length == 0:
        raise ProtocolViolation
    image = _receive(conn, length)
    if not protocol.has_magic(code, image):
        raise ProtocolViolation
    return Processed(format_code=code, data=image)


def _connect(path: str) -> socket.socket:
    family = getattr(socket, "AF_UNIX", None)
    if family is None:  # a development platform without Unix sockets
        raise WorkerDown
    conn = socket.socket(family, socket.SOCK_STREAM)
    try:
        conn.settimeout(CONNECT_TIMEOUT_SECONDS)
        conn.connect(path)
        conn.settimeout(REPLY_TIMEOUT_SECONDS)
    except OSError as error:
        conn.close()
        raise WorkerDown from error
    return conn


def process(data: bytes) -> Processed:
    """Send ``data`` to the image worker and return the checked, re-encoded image."""
    conn = _connect(str(settings.TRACKER_IMGWORKER_SOCKET))
    try:
        return exchange(conn, data)
    finally:
        conn.close()
