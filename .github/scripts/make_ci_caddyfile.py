#!/usr/bin/env python3
"""Make the CI copy of the Caddyfile (VD-02).

    make_ci_caddyfile.py [--uat] SOURCE TARGET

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
from collections.abc import Callable
from pathlib import Path

ISSUER_BLOCK = re.compile(r"^(?P<indent>[ \t]*)issuer acme \{\n.*?^(?P=indent)\}\n", re.S | re.M)


def make(text: str) -> str:
    """The Caddyfile text with its one ``issuer acme`` block replaced by ``issuer internal``."""
    if len(ISSUER_BLOCK.findall(text)) != 1:
        raise ValueError("the Caddyfile must hold exactly one 'issuer acme { ... }' block")
    return ISSUER_BLOCK.sub(lambda match: match.group("indent") + "issuer internal\n", text)


SITE_ADDRESS = re.compile(r"^\{\$TRACKER_PUBLIC_HOST\}:8443 \{$", re.M)
HTTPS_PORT = re.compile(r"^(?P<indent>[ \t]*)https_port 8443$", re.M)
STRICT_SNI = re.compile(r"^(?P<indent>[ \t]*)strict_sni_host on$", re.M)
FORWARDED_PROTO = re.compile(r"^(?P<indent>[ \t]*)header_up X-Forwarded-Proto https$", re.M)
REVERSE_PROXIES = 2  # the upload handle and the default handle of the HTTPS site
# GitHub's forwarder rewrites the browser's Origin and Referer to https://localhost:8443 (VD-14).
# Only exactly that origin is mapped back to the public name; any other Origin passes unchanged.
FORWARDER_ORIGIN = "header_up Origin ^https://localhost:8443$ https://{$TRACKER_PUBLIC_HOST}"
FORWARDER_REFERER = "header_up Referer ^https://localhost:8443/ https://{$TRACKER_PUBLIC_HOST}/"


def _replace_once(
    pattern: re.Pattern[str],
    text: str,
    replacement: Callable[[re.Match[str]], str],
    what: str,
    count: int = 1,
) -> str:
    if len(pattern.findall(text)) != count:
        raise ValueError(f"the Caddyfile must hold exactly {count} {what}")
    return pattern.sub(replacement, text)


def make_uat(text: str) -> str:
    """The CI copy plus the three changes of the UAT copy (VD-11), for a Codespace only.

    GitHub's port forwarder connects to localhost:8443 over TLS, with the SNI ``localhost`` or
    none, and sends the forwarded name as the Host header. So (a) the HTTPS site also serves
    ``localhost:8443`` (the internal CA issues for both), (b) ``default_sni`` is the public name
    for a client that sends no SNI, and (c) ``strict_sni_host`` is ``insecure_off`` (Caddy 2.11
    accepts only ``on`` or ``insecure_off``), because the SNI and the Host header differ by design
    there. (d) GitHub's forwarder also sends ``Host: localhost:8443`` to the Codespace (VD-13),
    so both reverse proxies send the public name to the app as the Host: the app, its
    ALLOWED_HOSTS and its CSRF origin check stay exactly as in production. The forwarder also
    rewrites the browser's Origin and Referer to ``https://localhost:8443`` (VD-14); exactly that
    origin is mapped back to the public name, and any other Origin passes unchanged, so a
    cross-site post is still refused. Each change needs
    exactly its anchors in the file.
    """
    copy = make(text)
    copy = _replace_once(
        SITE_ADDRESS,
        copy,
        lambda _m: "{$TRACKER_PUBLIC_HOST}:8443, localhost:8443 {",
        "HTTPS site address '{$TRACKER_PUBLIC_HOST}:8443 {'",
    )
    copy = _replace_once(
        HTTPS_PORT,
        copy,
        lambda m: m.group(0) + "\n" + m.group("indent") + "default_sni {$TRACKER_PUBLIC_HOST}",
        "'https_port 8443' line in the global options",
    )
    copy = _replace_once(
        STRICT_SNI,
        copy,
        lambda m: m.group("indent") + "strict_sni_host insecure_off",
        "'strict_sni_host on' line",
    )
    return _replace_once(
        FORWARDED_PROTO,
        copy,
        lambda m: "\n".join(
            [
                m.group(0),
                m.group("indent") + "header_up Host {$TRACKER_PUBLIC_HOST}",
                m.group("indent") + FORWARDER_ORIGIN,
                m.group("indent") + FORWARDER_REFERER,
            ]
        ),
        "'header_up X-Forwarded-Proto https' lines (one per reverse_proxy)",
        count=REVERSE_PROXIES,
    )


def main(argv: list[str]) -> int:
    uat = argv[1:2] == ["--uat"]
    if uat:
        argv = [argv[0], *argv[2:]]
    if len(argv) != 3:
        sys.stderr.write("usage: make_ci_caddyfile.py [--uat] SOURCE TARGET\n")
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
        handle.write(make_uat(text) if uat else make(text))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
