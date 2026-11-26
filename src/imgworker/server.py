"""The worker's socket server (MOD-008, API-044, ADR-015, SEC-072, SEC-087).

Linux only (it forks, sets rlimits and uses a Unix socket); on another platform the module is
empty and ``imgworker.__main__`` says so. One parent process listens on the Unix socket and
handles one connection at a time for the cheap steps: read the request, answer a ping, answer
"busy" at once when both job slots are taken, or fork a child. The child is the only place that
decodes. It runs in its own process group with the CPU, memory and file-size limits of ADR-006,
and the parent kills the whole group after 10 seconds of wall-clock time and after the child ends
(no process survives a job). A child that dies for any reason gets the "decode failed" reply from
the parent. The parent exits after 50 jobs or one hour, so Docker restarts it with a clean memory
image (ADR-015); it stops listening first and waits for the running jobs.

The decode itself is a function argument (``job``) only so that a test can run this loop with a
function that sleeps or allocates memory; the production entry point never passes one.
"""

from __future__ import annotations

import sys

if sys.platform != "win32":
    import contextlib
    import os
    import select
    import signal
    import socket
    import time
    from collections.abc import Callable
    from dataclasses import dataclass
    from typing import Final, NoReturn

    from imgworker import protocol
    from imgworker.jobs import run_job
    from imgworker.sockperm import share_socket

    MIB: Final = 1024 * 1024
    JOB_SLOTS: Final = 2
    MAX_JOBS: Final = 50
    MAX_AGE_SECONDS: Final = 3600.0
    JOB_TIMEOUT_SECONDS: Final = 10.0
    CPU_SECONDS: Final = 10
    ADDRESS_SPACE_BYTES: Final = 448 * MIB
    FILE_SIZE_BYTES: Final = 0  # a job writes no file: it decodes from memory (ADR-015)
    IO_TIMEOUT_SECONDS: Final = 5.0
    REPLY_TIMEOUT_SECONDS: Final = 10.0

    Job = Callable[[bytes], tuple[int, bytes]]

    @dataclass
    class _Running:
        conn: socket.socket
        started: float
        done_fd: int  # read end of the pipe in which the child reports "reply complete"
        killed: bool = False
        replied: bool = False

    def _recv_exact(conn: socket.socket, size: int) -> bytes | None:
        """Read exactly ``size`` bytes; None when the peer closes first."""
        chunks: list[bytes] = []
        remaining = size
        while remaining:
            chunk = conn.recv(min(remaining, MIB))
            if not chunk:
                return None
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def _send(conn: socket.socket, frame: bytes) -> None:
        with contextlib.suppress(OSError):  # the client is gone: nothing else to do
            conn.sendall(frame)

    def _listen(path: str, gid: int | None = None) -> socket.socket:
        with contextlib.suppress(FileNotFoundError):  # a stale socket file of a previous run
            os.unlink(path)
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        previous = os.umask(0o117)  # the socket is rw for the owner and the group only
        try:
            listener.bind(path)
        finally:
            os.umask(previous)
        if gid is not None:  # the group of the shared volume, whatever the directory passes on
            try:
                share_socket(path, gid)
            except BaseException:
                listener.close()
                raise
        listener.listen(8)
        return listener

    def _limit_child() -> None:
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))
        resource.setrlimit(resource.RLIMIT_AS, (ADDRESS_SPACE_BYTES, ADDRESS_SPACE_BYTES))
        resource.setrlimit(resource.RLIMIT_FSIZE, (FILE_SIZE_BYTES, FILE_SIZE_BYTES))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    def _report_failure(exc: BaseException) -> None:
        """Write one line to stderr: the exception class only (CR-002).

        Never the message and never the file bytes, which are untrusted and may be personal data.
        A worker fault (a bug, a failed ``sendall``) can then be told apart from a bad file in the
        container log. A failing write is ignored: the child must still reply and exit.
        """
        line = f"imgworker child: job failed: {type(exc).__name__}\n"
        with contextlib.suppress(OSError, ValueError):
            os.write(2, line.encode("ascii", "replace"))

    def _run_child(
        conn: socket.socket,
        data: bytes,
        job: Job,
        inherited: list[socket.socket],
        pipes: tuple[int, int, list[int]],
    ) -> NoReturn:
        """The forked child: limits, one job, one reply, exit. It never returns.

        ``pipes`` is (own read end, own write end, read ends of the other jobs). After the reply
        is sent completely the child writes one byte to its write end, so the parent knows the
        slot is about to be free (see ``_wait_for_finished``).
        """
        status = 1
        try:
            for other in inherited:
                other.close()
            for fd in (pipes[0], *pipes[2]):
                os.close(fd)
            os.setpgid(0, 0)
            _limit_child()
            conn.settimeout(REPLY_TIMEOUT_SECONDS)
            try:
                code, output = job(data)
            except Exception as exc:
                _report_failure(exc)
                conn.sendall(protocol.reply_frame(protocol.ERROR_DECODE))
            else:
                conn.sendall(protocol.reply_frame(code, output))
            os.write(pipes[1], b"1")
            status = 0
        except BaseException as exc:
            _report_failure(exc)
            status = 1
        finally:
            os._exit(status)

    def _kill_group(pid: int) -> None:
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            with contextlib.suppress(OSError):  # the process is already gone
                os.kill(pid, signal.SIGKILL)

    def _reap(running: dict[int, _Running], timeout: float) -> None:
        """Kill jobs past the wall-clock limit and finish the ones that ended."""
        now = time.monotonic()
        for pid, job in list(running.items()):
            if not job.killed and now - job.started > timeout:
                _kill_group(pid)
                job.killed = True
            try:
                # Look without reaping, so the process group number cannot be reused before
                # the group is killed.
                ended = os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
            except ChildProcessError:
                status = 1 << 8
            else:
                if ended is None:
                    continue
                _kill_group(pid)
                status = os.waitpid(pid, 0)[1]
            if not (os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0):
                _send(job.conn, protocol.reply_frame(protocol.ERROR_DECODE))
            job.conn.close()
            os.close(job.done_fd)
            del running[pid]

    def _has_replied(job: _Running) -> bool:
        """True once the child reported that its reply is complete (it is about to exit)."""
        if job.replied:
            return True
        if select.select([job.done_fd], [], [], 0)[0]:
            job.replied = os.read(job.done_fd, 1) == b"1"
        return job.replied

    def _wait_for_finished(running: dict[int, _Running], slots: int, timeout: float) -> None:
        """Free the slots of jobs whose reply is complete before a request is judged.

        A child writes its reply and then exits; the client can send its next request in between.
        Judging "busy" on the process table alone would count that finished job, so while a job
        has reported "reply complete" but is not reaped yet, wait for it (a few milliseconds,
        bounded). A job still working has not reported and is never waited for, so a real "busy"
        stays immediate. The number of live children never goes above ``slots``.
        """
        deadline = time.monotonic() + 2.0
        while len(running) >= slots and time.monotonic() < deadline:
            _reap(running, timeout)
            if len(running) < slots or not any(_has_replied(job) for job in running.values()):
                return
            time.sleep(0.002)

    def _handle(
        conn: socket.socket,
        listener: socket.socket,
        running: dict[int, _Running],
        job: Job,
        slots: int,
        timeout: float,
    ) -> bool:
        """Serve one connection; return True when it started a job."""
        conn.settimeout(IO_TIMEOUT_SECONDS)
        data: bytes | None
        try:
            header = _recv_exact(conn, protocol.REQUEST_HEADER.size)
            if header is None:
                conn.close()
                return False
            (length,) = protocol.REQUEST_HEADER.unpack(header)
            if length == 0:  # the health ping
                _send(conn, protocol.reply_frame(protocol.CODE_OK))
                conn.close()
                return False
            data = _recv_exact(conn, length) if length <= protocol.MAX_REQUEST else None
        except OSError:
            data = None
        if data is None:  # a violation by the peer: close the connection
            conn.close()
            return False
        _wait_for_finished(running, slots, timeout)
        if len(running) >= slots:
            _send(conn, protocol.reply_frame(protocol.ERROR_BUSY))
            conn.close()
            return False
        read_end, write_end = os.pipe()
        pid = os.fork()
        if pid == 0:
            _run_child(
                conn,
                data,
                job,
                [listener, *(entry.conn for entry in running.values())],
                (read_end, write_end, [entry.done_fd for entry in running.values()]),
            )
        os.close(write_end)
        with contextlib.suppress(OSError):  # also done by the child; whoever is first wins
            os.setpgid(pid, pid)
        running[pid] = _Running(conn, time.monotonic(), read_end)
        return True

    def serve(
        path: str,
        *,
        job: Job = run_job,
        max_jobs: int = MAX_JOBS,
        max_age: float = MAX_AGE_SECONDS,
        slots: int = JOB_SLOTS,
        job_timeout: float = JOB_TIMEOUT_SECONDS,
        socket_gid: int | None = None,
    ) -> int:
        """Serve until ``max_jobs`` jobs or ``max_age`` seconds; return the number of jobs."""
        listener = _listen(path, socket_gid)
        running: dict[int, _Running] = {}
        started = time.monotonic()
        jobs = 0
        listening = True
        try:
            while True:
                _reap(running, job_timeout)
                if jobs >= max_jobs or time.monotonic() - started >= max_age:
                    if listening:  # stop taking connections, let the running jobs finish
                        listener.close()
                        listening = False
                    if not running:
                        return jobs
                    time.sleep(0.02)
                    continue
                if not select.select([listener], [], [], 0.05)[0]:
                    continue
                conn, _ = listener.accept()
                if _handle(conn, listener, running, job, slots, job_timeout):
                    jobs += 1
        finally:
            listener.close()
            with contextlib.suppress(FileNotFoundError):
                os.unlink(path)
