"""Run the image worker's server loop with a test job (tests only, never imported by the app).

``python imgworker_hooks.py <socket> <mode> <max_jobs> <job_timeout>`` starts ``imgworker.server``
with the job function named by ``mode``. The production entry point (``python -m imgworker``)
never takes a job argument; this script exists so that the limits of the server can be tested with
a job that sleeps, allocates memory or dies. The modes:

- ``real``: the production job (``imgworker.jobs.run_job``)
- ``hold``: waits 2 seconds, then answers with a PNG-looking reply
- ``hold8``: waits 8 seconds, then answers with a PNG-looking reply (TC-221: every decode held 8 s)
- ``sleep``: waits a minute (the wall-clock limit must kill it)
- ``memory``: allocates 700 MiB (the address-space limit of 448 MiB must stop it)
- ``crash``: ends the child at once without a reply
- ``raise``: raises an error whose message holds the request bytes (the log shows the class only)
- ``hold9`` and ``hold11``: wait 9 or 11 seconds, then run the production job (TC-141: inside and
  beyond the 10 second limit)
- ``spin``: burns CPU without end (the CPU and wall-clock limits must kill it, TC-317)
- ``memory_slow``: waits one second, then allocates 700 MiB (TC-222)
"""

from __future__ import annotations

import os
import sys
import time

from imgworker import protocol
from imgworker.jobs import run_job
from imgworker.server import serve

REPLY = (protocol.FORMAT_PNG, b"\x89PNG\r\n\x1a\n" + b"x" * 32)


def hold(data: bytes) -> tuple[int, bytes]:
    time.sleep(2.0)
    return REPLY


def hold8(data: bytes) -> tuple[int, bytes]:
    time.sleep(8.0)
    return REPLY


def sleep_a_minute(data: bytes) -> tuple[int, bytes]:
    time.sleep(60)
    return REPLY


def allocate(data: bytes) -> tuple[int, bytes]:
    block = bytearray(700 * 1024 * 1024)
    return REPLY[0], REPLY[1] + bytes(block[:1])


def crash(data: bytes) -> tuple[int, bytes]:
    os._exit(3)


def fail(data: bytes) -> tuple[int, bytes]:
    raise ValueError("content: " + data.decode("ascii", "replace"))


def held_then_real(seconds: float):  # type: ignore[no-untyped-def]
    def job(data: bytes) -> tuple[int, bytes]:
        time.sleep(seconds)
        return run_job(data)

    return job


def spin(data: bytes) -> tuple[int, bytes]:
    while True:
        pass


def allocate_slowly(data: bytes) -> tuple[int, bytes]:
    time.sleep(1.0)
    return allocate(data)


JOBS = {
    "real": run_job,
    "hold": hold,
    "hold8": hold8,
    "sleep": sleep_a_minute,
    "memory": allocate,
    "crash": crash,
    "raise": fail,
    "hold9": held_then_real(9.0),
    "hold11": held_then_real(11.0),
    "spin": spin,
    "memory_slow": allocate_slowly,
}

if __name__ == "__main__":
    path, mode, max_jobs, job_timeout = sys.argv[1:5]
    serve(path, job=JOBS[mode], max_jobs=int(max_jobs), job_timeout=float(job_timeout))
