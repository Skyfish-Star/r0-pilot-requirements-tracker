"""INC-10 tests of the image worker's socket server (MOD-008, API-044; SEC-072, SEC-087).

The server forks, sets rlimits and listens on a Unix socket, so these tests run where those exist
(the Linux CI runner) and are skipped on the Windows development PC. Each test starts the server
as a separate process with a test job (``imgworker_hooks.py``) and talks to it over the socket.
The limits of the real decoder (CPU, memory, pixels, frames) are phase 5 (TC-317, TC-221, TC-222).
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from attachments import imgclient
from attachments_support import image_bytes
from imgworker import protocol
from imgworker.ping import ping

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="fork, rlimits and Unix sockets exist on Linux only"
)

HOOKS = Path(__file__).with_name("imgworker_hooks.py")
SRC = Path(__file__).resolve().parent.parent / "src"


class Worker:
    def __init__(self, path: str, process: subprocess.Popen[bytes]) -> None:
        self.path = path
        self.process = process

    def connect(self, timeout: float = 15.0) -> socket.socket:
        conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        conn.settimeout(timeout)
        conn.connect(self.path)
        return conn

    def children(self) -> list[int]:
        """Process IDs whose parent is the worker (read from /proc)."""
        found = []
        for entry in os.listdir("/proc"):
            if entry.isdigit():
                try:
                    stat = Path(f"/proc/{entry}/stat").read_text()
                except OSError:
                    continue
                if int(stat.rsplit(")", 1)[1].split()[1]) == self.process.pid:
                    found.append(int(entry))
        return found


@pytest.fixture
def start() -> Iterator[Any]:
    directory = tempfile.mkdtemp(prefix="imgw")  # a short path: Unix socket paths are limited
    started: list[Worker] = []

    def run(mode: str, max_jobs: int = 50, job_timeout: float = 10.0, stderr: Any = None) -> Worker:
        path = os.path.join(directory, "w.sock")
        env = {**os.environ, "PYTHONPATH": str(SRC), "PYTHONDONTWRITEBYTECODE": "1"}
        process = subprocess.Popen(  # fixed argv built by the test, no shell
            [sys.executable, str(HOOKS), path, mode, str(max_jobs), str(job_timeout)],
            env=env,
            stderr=stderr,
        )
        worker = Worker(path, process)
        started.append(worker)
        deadline = time.monotonic() + 20
        while not ping(path):
            assert process.poll() is None, "the worker process ended at start"
            assert time.monotonic() < deadline, "the worker did not answer its ping"
            time.sleep(0.1)
        return worker

    yield run
    for worker in started:
        worker.process.kill()
        worker.process.wait(10)
    shutil.rmtree(directory, ignore_errors=True)


def ask(worker: Worker, data: bytes) -> imgclient.Processed:
    conn = worker.connect()
    try:
        return imgclient.exchange(conn, data)
    finally:
        conn.close()


def send(conn: socket.socket, data: bytes) -> None:
    conn.sendall(protocol.request_frame(data))


def read_reply(conn: socket.socket) -> tuple[int, int]:
    """Return ``(code, length)`` of the reply and read its body."""
    header = b""
    while len(header) < protocol.REPLY_HEADER.size:
        chunk = conn.recv(protocol.REPLY_HEADER.size - len(header))
        assert chunk, "the connection closed before a reply"
        header += chunk
    length, code = protocol.REPLY_HEADER.unpack(header)
    remaining = length
    while remaining:
        chunk = conn.recv(remaining)
        assert chunk
        remaining -= len(chunk)
    return code, length


def test_a_job_round_trip_and_the_health_ping(start: Any) -> None:
    worker = start("real")
    assert ping(worker.path)
    for fmt, code in (("PNG", 1), ("JPEG", 2), ("WEBP", 3), ("GIF", 4)):
        result = ask(worker, image_bytes(fmt))
        assert result.format_code == code
    with pytest.raises(imgclient.DecodeFailed):
        ask(worker, b"%PDF-1.4 not an image")
    assert ping(worker.path)  # the parent survives a refused file


def test_sequential_jobs_each_started_after_the_previous_reply_all_succeed(start: Any) -> None:
    # A slot must be free as soon as its job's reply is complete, even if the child has not been
    # reaped yet (the cause of 503 on back-to-back uploads): 12 jobs, one at a time.
    worker = start("real")
    for number in range(12):
        fmt = ("PNG", "JPEG", "WEBP", "GIF")[number % 4]
        assert ask(worker, image_bytes(fmt)).format_code == (number % 4) + 1


def test_a_third_job_gets_busy_at_once_while_two_run(start: Any) -> None:
    worker = start("hold")
    first, second, third = worker.connect(), worker.connect(), worker.connect(timeout=1.0)
    try:
        send(first, b"one")
        send(second, b"two")
        send(third, b"three")
        started = time.monotonic()
        assert read_reply(third) == (protocol.ERROR_BUSY, 0)
        assert time.monotonic() - started < 1.0  # "at once", while the jobs hold for 2 s
        first.settimeout(10)
        second.settimeout(10)
        assert read_reply(first)[0] == protocol.FORMAT_PNG
        assert read_reply(second)[0] == protocol.FORMAT_PNG
    finally:
        for conn in (first, second, third):
            conn.close()
    assert ask(worker, b"four").format_code == protocol.FORMAT_PNG  # a slot is free again


def test_a_job_past_the_wall_clock_is_killed_with_its_whole_group(start: Any) -> None:
    worker = start("sleep", job_timeout=1.0)
    began = time.monotonic()
    with pytest.raises(imgclient.DecodeFailed):
        ask(worker, b"slow")
    assert time.monotonic() - began < 8
    deadline = time.monotonic() + 5
    while worker.children() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert worker.children() == []  # no process survives the job
    assert ping(worker.path)


def test_a_job_above_448_mib_of_memory_is_a_decode_failure(start: Any) -> None:
    worker = start("memory")
    with pytest.raises(imgclient.DecodeFailed):
        ask(worker, b"big")
    assert ping(worker.path)


def test_a_child_that_dies_without_a_reply_is_a_decode_failure(start: Any) -> None:
    worker = start("crash")
    with pytest.raises(imgclient.DecodeFailed):
        ask(worker, b"die")
    assert ping(worker.path)


def test_a_failing_job_logs_the_exception_class_only_and_still_replies_decode_failed(
    start: Any, tmp_path: Path
) -> None:
    """CR-002: a worker fault is visible in the log; the file bytes and the message never are."""
    # A pipe, as in the container (the log driver reads a pipe). A regular file would not work:
    # the child has RLIMIT_FSIZE 0 (ADR-015), so any write to a file fails. The child writes the
    # line before it sends the reply, so the reply proves the line is already in the pipe.
    read_end, write_end = os.pipe()
    try:
        worker = start("raise", stderr=write_end)
        os.close(write_end)
        write_end = -1
        with pytest.raises(imgclient.DecodeFailed):
            ask(worker, b"personal-file-content")
        assert ping(worker.path)
        worker.process.kill()
        worker.process.wait(10)
        with os.fdopen(read_end, "rb") as reader:
            read_end = -1
            text = reader.read().decode("utf-8")  # EOF once the child has exited too
    finally:
        for fd in (read_end, write_end):
            if fd >= 0:
                os.close(fd)
    assert "imgworker child: job failed: ValueError" in text
    assert "personal-file-content" not in text and "content:" not in text


def test_a_request_over_the_cap_or_cut_short_closes_the_connection(start: Any) -> None:
    worker = start("real")
    conn = worker.connect()
    conn.sendall(protocol.REQUEST_HEADER.pack(protocol.MAX_REQUEST + 1))
    assert conn.recv(1) == b""  # closed without a reply
    conn.close()
    conn = worker.connect()
    conn.sendall(protocol.REQUEST_HEADER.pack(100) + b"ten bytes!")
    conn.close()  # the peer leaves in the middle of its request
    assert ping(worker.path)


def test_the_worker_stops_after_its_job_limit_and_removes_its_socket(start: Any) -> None:
    worker = start("real", max_jobs=2)
    ask(worker, image_bytes("PNG"))
    ask(worker, image_bytes("PNG"))
    assert worker.process.wait(20) == 0  # the container restarts it with a clean memory image
    assert not os.path.exists(worker.path)
    assert not ping(worker.path)


def test_the_socket_is_not_open_to_other_users(start: Any) -> None:
    worker = start("real")
    mode = os.stat(worker.path).st_mode & 0o777
    assert mode & 0o007 == 0 and mode & 0o660 == 0o660
