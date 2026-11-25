"""The restore gate (MOD-001, MOD-011, SEC-085, API-035, API-036).

Every request except ``/healthz`` (answered earlier by the WSGI wrapper) is refused with 503 while
``ops_state`` says a restore is pending. The gate **fails closed**: a missing or unknown
``restore_state``, ``restore_reason`` or ``ledger_review`` row, or a ledger review that is
``unreviewed``, closes it, and so does any state other than ``clear`` (``opsmgmt.restore_state``).
It reads the rows on every request, so ``begin_restore`` and the detector take effect at once.

It sits right after WhiteNoise and in front of everything else (CD-14: ``/static/`` keeps
answering, so the 503 page is styled; static files hold no data), so a closed gate answers
before a session, a user or a view is touched. Because it runs outside
``ATOMIC_REQUESTS``, its reads and the detector's writes are in autocommit.

The 503 text is chosen by one request attribute that only this middleware sets
(``RESTORE_GATE_ATTRIBUTE``): ``handler503`` shows ``msg.err_503_restore`` for it and the generic
``msg.err_503`` for every other 503. Nothing is read from the request, so a header such as
``X-Restore-Gate`` changes nothing (TC-273). If ``ops_state`` cannot be read at all (a database
outage) the gate also answers 503, with the generic text and no marker: the service is down, it is
not being restored.

At the first request of a worker it reconciles the ledger and runs the detector, and then runs the
detector every five minutes (SD-03, MOD-010). A check that raises any error other than a database
error **closes the gate** (CR-001, CD-19): the request is answered 503 with the generic text (no
restore marker, because nothing is known to be restored) and one ERROR line with the traceback is
written. The same check is tried again at the next request, so the gate stays closed until the
check passes: the fault is fixed, or ``post_restore`` has brought the ledger and the baseline right.
No restored data is served unchecked, even though a bug in the detector takes the app offline.
When the decision below closes the gate it writes one WARNING line with the reason (``manual``,
``detected``, ``ledger_review`` or ``unknown``).
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from django.conf import settings
from django.db import DatabaseError
from django.http import HttpRequest, HttpResponse

from opsmgmt import checks, restore_detector, restore_state
from privacy import ledger
from tracker.errors import RESTORE_GATE_ATTRIBUTE, handler503

logger = logging.getLogger("tracker.restore_gate")


class RestoreGateMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response
        self.schedule = checks.Schedule()
        self._retry: str | None = None  # the kind of run that failed and is tried again

    def _run_checks(self) -> bool:
        """Run the check that is due; False when it raised a non-database error (gate closed)."""
        due = self.schedule.claim() or self._retry
        if due is None:
            return True
        try:
            if due == checks.START:
                ledger.reconcile_on_start()
            restore_detector.check()
        except DatabaseError:
            raise
        except Exception:
            # The class and place are in the traceback; no request data is logged.
            self._retry = due
            logger.exception("restore check failed, the restore gate stays closed")
            return False
        self._retry = None
        return True

    def __call__(self, request: HttpRequest) -> HttpResponse:
        try:
            if getattr(settings, "TRACKER_RESTORE_CHECKS", True) and not self._run_checks():
                return handler503(request)
            gate = restore_state.gate()
        except DatabaseError:
            logger.error("restore gate: ops_state could not be read, answering 503")
            return handler503(request)
        if gate.closed:
            logger.warning("restore gate closed, reason=%s", gate.reason)
            setattr(request, RESTORE_GATE_ATTRIBUTE, True)
            return handler503(request)
        return self.get_response(request)
