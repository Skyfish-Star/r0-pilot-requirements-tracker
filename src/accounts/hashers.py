"""Argon2id password hasher with the parameters of ADR-002 (MOD-004, SEC-003).

Memory 65,536 KiB (64 MiB), time cost 3, parallelism 1: above the SEC-003 floor of 19,456 KiB,
2 iterations and parallelism 1. The parameters are part of every encoded hash, so a later change
is picked up by ``must_update`` and old hashes keep verifying until they are rehashed.
"""

from __future__ import annotations

from django.contrib.auth.hashers import Argon2PasswordHasher


class TrackerArgon2PasswordHasher(Argon2PasswordHasher):
    time_cost = 3
    memory_cost = 65536
    parallelism = 1
