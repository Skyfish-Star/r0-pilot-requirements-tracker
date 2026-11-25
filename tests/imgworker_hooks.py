"""Run the image worker's server loop with a test job (tests only, never imported by the app).

``python imgworker_hooks.py <socket> <mode> <max_jobs> <job_timeout>`` starts ``imgworker.server``
with the job function named by ``mode``. The production entry point (``python -m imgworker``)
never takes a job argument; this script exists so that the limits of the server can be tested with
a job that sleeps, allocates memory or dies. The modes:

- ``real``: the production job (``imgworker.jobs.run_job``)
- ``hold``: waits 2 seconds, then answers with a PNG-looking reply
- ``sleep``: waits a minute (the wall-clock limit must kill it)
- ``memory``: allocates 700 MiB (the address-space limit of 448 MiB must stop it)
- ``crash``: ends the child at once without a reply
- ``raise``: raises an error whose message holds the request bytes (the log shows the class only)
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


JOBS = {
    "real": run_job,
    "hold": hold,
    "sleep": sleep_a_minute,
    "memory": allocate,
    "crash": crash,
    "raise": fail,
}

if __name__ == "__main__":
    path, mode, max_jobs, job_timeout = sys.argv[1:5]
    serve(path, job=JOBS[mode], max_jobs=int(max_jobs), job_timeout=float(job_timeout))
