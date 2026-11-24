"""INC-10 tests of the app's client of the image worker (MOD-007 ``imgclient``; API-044, SEC-087).

The client is tested against a fake worker on a connected socket pair, so they run locally without
a database or a Unix socket. They check the return path of ADR-015: a reply is trusted only when
its length, code and magic number are right. TC-249 and TC-258 (socket absent) are in
``test_attachments_upload.py``; the absent-socket answer of the client itself is checked here too.
"""

from __future__ import annotations

import socket
import struct
import threading
from pathlib import Path
from typing import Any

import pytest

from attachments import imgclient
from attachments_support import image_bytes
from imgworker import protocol

PNG = image_bytes("PNG")


class FakeWorker:
    """Reads one request from its end of a socket pair, then sends ``reply`` and closes."""

    def __init__(self, reply: bytes, *, close: bool = True) -> None:
        self.client, self.server = socket.socketpair()
        self.request = b""
        self._reply = reply
        self._close = close
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _read(self, size: int) -> bytes:
        data = b""
        while len(data) < size:
            chunk = self.server.recv(size - len(data))
            if not chunk:
                break
            data += chunk
        return data

    def _run(self) -> None:
        try:
            header = self._read(protocol.REQUEST_HEADER.size)
            (length,) = protocol.REQUEST_HEADER.unpack(header)
            self.request = header + self._read(length)
            if self._reply:
                self.server.sendall(self._reply)
        except OSError:
            pass
        finally:
            if self._close:
                self.server.close()

    def finish(self) -> None:
        self._thread.join(10)
        self.client.close()
        self.server.close()


def ask(reply: bytes, data: bytes = PNG, **kwargs: Any) -> imgclient.Processed:
    worker = FakeWorker(reply, **kwargs)
    try:
        return imgclient.exchange(worker.client, data)
    finally:
        worker.finish()


def frame(code: int, body: bytes, length: int | None = None) -> bytes:
    return struct.pack(">IB", len(body) if length is None else length, code) + body


def test_a_valid_reply_for_each_format_is_returned_with_its_code() -> None:
    samples = {
        protocol.FORMAT_PNG: image_bytes("PNG"),
        protocol.FORMAT_JPEG: image_bytes("JPEG"),
        protocol.FORMAT_WEBP: image_bytes("WEBP"),
        protocol.FORMAT_GIF: image_bytes("GIF"),
    }
    for code, body in samples.items():
        result = ask(frame(code, body))
        assert result == imgclient.Processed(format_code=code, data=body)


def test_the_request_is_a_four_byte_length_and_the_bytes() -> None:
    worker = FakeWorker(frame(protocol.FORMAT_PNG, PNG))
    try:
        imgclient.exchange(worker.client, PNG)
    finally:
        worker.finish()
    assert worker.request == struct.pack(">I", len(PNG)) + PNG


def test_the_worker_busy_code_is_worker_busy_and_the_decode_code_is_decode_failed() -> None:
    with pytest.raises(imgclient.WorkerBusy):
        ask(frame(protocol.ERROR_BUSY, b""))
    with pytest.raises(imgclient.DecodeFailed):
        ask(frame(protocol.ERROR_DECODE, b""))


@pytest.mark.parametrize(
    ("reply", "why"),
    [
        (frame(protocol.FORMAT_PNG, b"", length=protocol.MAX_REPLY + 1), "length over the cap"),
        (frame(protocol.FORMAT_PNG, b"", length=2**32 - 1), "huge announced length"),
        (frame(99, PNG), "unknown code"),
        (frame(0, b""), "the ping code as an answer"),
        (frame(protocol.FORMAT_JPEG, PNG), "magic number of another format"),
        (frame(protocol.FORMAT_PNG, b"\x00" * 64), "no magic number"),
        (frame(protocol.FORMAT_PNG, b""), "a format code with no bytes"),
        (frame(protocol.ERROR_BUSY, b"x"), "an error code with bytes"),
        (frame(protocol.ERROR_DECODE, b"x"), "an error code with bytes"),
        (frame(protocol.FORMAT_WEBP, b"RIFF\x00\x00\x00\x00WEBX"), "RIFF but not WebP"),
    ],
)
def test_a_reply_that_breaks_a_rule_of_the_return_path_is_refused(reply: bytes, why: str) -> None:
    with pytest.raises(imgclient.ProtocolViolation):
        ask(reply)


def test_the_body_is_not_read_when_the_announced_length_is_over_the_cap() -> None:
    # The header announces 12,000,001 bytes; a body is never read, so a peer that would send
    # gigabytes costs the app nothing. The fake worker keeps the connection open and silent.
    worker = FakeWorker(frame(protocol.FORMAT_PNG, b"", length=protocol.MAX_REPLY + 1), close=False)
    try:
        with pytest.raises(imgclient.ProtocolViolation):
            imgclient.exchange(worker.client, PNG)
    finally:
        worker.finish()


def test_a_reply_that_ends_early_or_never_comes_is_worker_down() -> None:
    with pytest.raises(imgclient.WorkerDown):
        ask(b"")  # closes without a reply
    with pytest.raises(imgclient.WorkerDown):
        ask(struct.pack(">IB", 100, protocol.FORMAT_PNG) + PNG[:20])  # shorter than announced
    with pytest.raises(imgclient.WorkerDown):
        ask(b"\x00\x00")  # a header cut short
    silent = FakeWorker(b"", close=False)
    silent.client.settimeout(0.2)
    try:
        with pytest.raises(imgclient.WorkerDown):
            imgclient.exchange(silent.client, PNG)
    finally:
        silent.finish()


def test_a_request_must_be_between_one_and_ten_million_bytes() -> None:
    left, right = socket.socketpair()
    try:
        with pytest.raises(ValueError, match="1 to 10,000,000"):
            imgclient.exchange(left, b"")
        with pytest.raises(ValueError, match="1 to 10,000,000"):
            imgclient.exchange(left, b"\x00" * (protocol.MAX_REQUEST + 1))
    finally:
        left.close()
        right.close()


def test_an_absent_socket_is_worker_down(settings: Any, tmp_path: Path) -> None:
    settings.TRACKER_IMGWORKER_SOCKET = str(tmp_path / "absent.sock")
    with pytest.raises(imgclient.WorkerDown):
        imgclient.process(PNG)


def test_the_frames_the_client_builds_stay_inside_the_protocol_caps() -> None:
    assert protocol.request_frame(b"abc") == b"\x00\x00\x00\x03abc"
    with pytest.raises(ValueError, match="request too long"):
        protocol.request_frame(b"\x00" * (protocol.MAX_REQUEST + 1))
    with pytest.raises(ValueError, match="reply too long"):
        protocol.reply_frame(protocol.FORMAT_PNG, b"\x00" * (protocol.MAX_REPLY + 1))
    assert protocol.MAX_REQUEST == 10_000_000 and protocol.MAX_REPLY == 12_000_000
