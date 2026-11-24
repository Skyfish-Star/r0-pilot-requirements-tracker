"""The health ping of the image worker (MOD-008): a request of length 0 gets ``CODE_OK``."""

from __future__ import annotations

import socket

from imgworker import protocol


def ping(path: str, timeout: float = 2.0) -> bool:
    """True when the worker on the Unix socket ``path`` answers the ping."""
    family = getattr(socket, "AF_UNIX", None)
    if family is None:
        return False
    try:
        with socket.socket(family, socket.SOCK_STREAM) as conn:
            conn.settimeout(timeout)
            conn.connect(path)
            conn.sendall(protocol.request_frame(b""))
            reply = b""
            while len(reply) < protocol.REPLY_HEADER.size:
                chunk = conn.recv(protocol.REPLY_HEADER.size - len(reply))
                if not chunk:
                    return False
                reply += chunk
    except OSError:
        return False
    length, code = protocol.REPLY_HEADER.unpack(reply)
    return bool(length == 0 and code == protocol.CODE_OK)
