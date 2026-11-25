"""Process check for the containers that run supercronic (ADR-014: "pgrep supercronic").

The images carry no ``procps``, so the check reads ``/proc/<pid>/comm`` itself:
``python proccheck.py supercronic`` exits 0 when a process of that name runs, 1 otherwise.
"""

from __future__ import annotations

import sys
from pathlib import Path


def running(name: str, proc: Path = Path("/proc")) -> bool:
    """True when a process whose command name is ``name`` exists under ``proc``."""
    for comm in proc.glob("[0-9]*/comm"):
        try:
            if comm.read_text(encoding="utf-8").strip() == name:
                return True
        except OSError:
            continue  # the process ended while the list was read
    return False


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        sys.stderr.write("usage: proccheck.py NAME\n")
        return 2
    return 0 if running(argv[1]) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
