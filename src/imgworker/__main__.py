"""``python -m imgworker serve`` runs the worker, ``python -m imgworker ping`` checks it."""

from __future__ import annotations

import importlib
import os
import sys

from imgworker.ping import ping

DEFAULT_SOCKET = "/imgsock/imgworker.sock"


def main(argv: list[str]) -> int:
    command = argv[1] if len(argv) > 1 else "serve"
    path = os.environ.get("IMGWORKER_SOCKET", DEFAULT_SOCKET)
    if command == "ping":
        return 0 if ping(path) else 1
    if command == "serve":
        if sys.platform == "win32":
            sys.stderr.write("the image worker runs on Linux only\n")
            return 2
        importlib.import_module("imgworker.server").serve(path)  # Linux only
        return 0
    sys.stderr.write("usage: python -m imgworker [serve|ping]\n")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
