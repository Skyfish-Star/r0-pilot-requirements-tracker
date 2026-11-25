"""Container health probes that need no extra tool in the image (API-001, ADR-014).

``python healthcheck.py http http://127.0.0.1:8000/healthz`` exits 0 when the answer is 200 and the
body is ``ok``. ``python healthcheck.py tcp db 3306 [seconds]`` exits 0 as soon as the port accepts
a connection and retries for the given number of seconds (the start-up wait of the services that
need the database, ADR-014). Only the loopback address and plain HTTP are allowed for ``http``:
the probe is a check from inside the container, never a client.
"""

from __future__ import annotations

import http.client
import socket
import sys
import time
import urllib.parse
from typing import Final

LOOPBACK: Final = ("127.0.0.1", "localhost")
EXPECTED_BODY: Final = b"ok"


def http_ok(url: str, timeout: float = 5.0) -> bool:
    """True when ``url`` (plain HTTP on the loopback address) answers 200 with the body ``ok``."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "http" or parts.hostname not in LOOPBACK:
        raise ValueError("only http on the loopback address is allowed")
    conn = http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=timeout)
    try:
        conn.request("GET", parts.path or "/")
        reply = conn.getresponse()
        return bool(reply.status == 200 and reply.read(16) == EXPECTED_BODY)
    except OSError:
        return False
    finally:
        conn.close()


def tcp_ready(host: str, port: int, seconds: float) -> bool:
    """True when ``host:port`` accepts a connection within ``seconds`` (retries every second)."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            with socket.create_connection((host, port), timeout=2.0):
                return True
        except OSError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(1.0)


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "http":
        return 0 if http_ok(argv[2]) else 1
    if len(argv) in (4, 5) and argv[1] == "tcp":
        seconds = float(argv[4]) if len(argv) == 5 else 0.0
        return 0 if tcp_ready(argv[2], int(argv[3]), seconds) else 1
    sys.stderr.write("usage: healthcheck.py http URL | tcp HOST PORT [SECONDS]\n")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
