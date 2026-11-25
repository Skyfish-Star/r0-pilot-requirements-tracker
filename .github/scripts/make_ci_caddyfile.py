#!/usr/bin/env python3
"""Make the CI copy of the Caddyfile (VD-02).

    make_ci_caddyfile.py SOURCE TARGET

The proxy of the compose stack asks Let's Encrypt for its certificate. A CI runner cannot get one
for a test name, so the stack that CI starts uses Caddy's own internal CA. The copy is the real
file with exactly one change: the ``issuer acme { ... }`` block of the site block becomes
``issuer internal``. Everything else (ports, headers, limits, log filters, routes) is the file
that goes to production. ``tests/test_stack_harness.py`` proves that the two differ in that block
only. The target must not be inside ``src/``: the production file is never changed.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ISSUER_BLOCK = re.compile(r"^(?P<indent>[ \t]*)issuer acme \{\n.*?^(?P=indent)\}\n", re.S | re.M)


def make(text: str) -> str:
    """The Caddyfile text with its one ``issuer acme`` block replaced by ``issuer internal``."""
    if len(ISSUER_BLOCK.findall(text)) != 1:
        raise ValueError("the Caddyfile must hold exactly one 'issuer acme { ... }' block")
    return ISSUER_BLOCK.sub(lambda match: match.group("indent") + "issuer internal\n", text)


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        sys.stderr.write("usage: make_ci_caddyfile.py SOURCE TARGET\n")
        return 2
    source, target = Path(argv[1]).resolve(), Path(argv[2]).resolve()
    repo_src = Path(__file__).resolve().parents[2] / "src"
    if target == source or repo_src in target.parents:
        sys.stderr.write("the target must be outside src/ and not the source file\n")
        return 2
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open(encoding="utf-8", newline="") as handle:
        text = handle.read()
    with target.open("w", encoding="utf-8", newline="") as handle:
        handle.write(make(text))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
