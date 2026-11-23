"""Per-address login throttle (MOD-004, DAT-010, DAT-011, SEC-005, SEC-067, SEC-070).

Every wrong password, wrong TOTP code and wrong recovery code adds one ``login_failure`` row for
the client address. The tenth failure within five minutes starts a 15-minute block: one
``login_throttle`` row holding ``blocked_until``. Counting rows alone would end the block after
five minutes, which is why the block is state of its own. The block is checked before any
hashing, so a blocked address costs the server one indexed read. A block already running is not
extended by late failures and is audited once (``audit_logged_at``).

All times come from ``django.utils.timezone.now()`` so a test can freeze and advance the clock.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Final

from django.http import HttpRequest

from accounts.models import LoginFailure, LoginThrottle
from sessions_app.helpers import client_address, pack_address

FAILURE_WINDOW: Final = timedelta(minutes=5)
FAILURE_LIMIT: Final = 10
BLOCK_DURATION: Final = timedelta(minutes=15)

# A request whose connection has no valid address shares one key, so it cannot dodge the limit.
UNKNOWN_ADDRESS: Final = "192.0.2.0"  # TEST-NET-1 (RFC 5737): a throttle key, never a route


def request_address(request: HttpRequest) -> str:
    """The client address text used as throttle key and audit address (ADR-013)."""
    return client_address(request) or UNKNOWN_ADDRESS


def is_blocked(address: str, now: datetime) -> bool:
    """True while ``address`` has a running block (checked before any hashing)."""
    packed = pack_address(address)
    return bool(LoginThrottle.objects.filter(address=packed, blocked_until__gt=now).exists())


def record_failure(address: str, user_id: int | None, now: datetime) -> bool:
    """Count one failure; return True when it started a new block (the caller audits it)."""
    packed = pack_address(address)
    LoginFailure.objects.create(address=packed, user_id=user_id, failed_at=now)
    recent = LoginFailure.objects.filter(address=packed, failed_at__gt=now - FAILURE_WINDOW)
    if recent.count() < FAILURE_LIMIT:
        return False
    if LoginThrottle.objects.filter(address=packed, blocked_until__gt=now).exists():
        return False  # a block is already running: do not extend it, do not audit it again
    LoginThrottle(address=packed, blocked_until=now + BLOCK_DURATION, audit_logged_at=now).save()
    return True
