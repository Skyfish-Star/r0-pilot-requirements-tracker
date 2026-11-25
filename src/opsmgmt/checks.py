"""When the app-side restore checks run (MOD-001, MOD-011, SD-03).

The restore gate calls the detector "at start-up and every five minutes" per worker, and the ledger
reconciliation at start-up (MOD-010). Start-up is the first request a worker process handles, not
``AppConfig.ready``: ``ready`` also runs for ``migrate`` and the management commands, before the
tables exist. ``Schedule.claim`` tells exactly one thread when a run is due; the clock is a
parameter, so the rule is tested without a database or a wait.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Final

START: Final = "start"
PERIODIC: Final = "periodic"

INTERVAL_SECONDS: Final = 300.0


class Schedule:
    """Hands out ``START`` once, then ``PERIODIC`` each time ``interval`` seconds have passed."""

    def __init__(
        self,
        interval: float = INTERVAL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._interval = interval
        self._clock = clock
        self._lock = threading.Lock()
        self._last: float | None = None

    def claim(self) -> str | None:
        """``START``, ``PERIODIC`` or None; a run is handed to one caller only."""
        with self._lock:
            now = self._clock()
            if self._last is None:
                self._last = now
                return START
            if now - self._last >= self._interval:
                self._last = now
                return PERIODIC
            return None
