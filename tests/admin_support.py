"""Shared helpers of the Admin screen tests (INC-06): admins, clients, confirm tokens, threads.

Every value is generated. A signed-in Admin needs TOTP, otherwise the forced-enrolment middleware
redirects every request (REQ-049).
"""

from __future__ import annotations

import re
import threading
from typing import Any

from django.db import connections
from django.test import Client

from accounts.models import User
from accounts_support import make_user, signed_in_client
from audit.models import AuditLog
from sessions_app.models import ActionToken

LIST = "/manage/users/"
UPDATED = "/manage/users/?notice=user_updated"
CONFIRM_TOKEN = re.compile(r'name="confirm_token" value="([^"]*)"')
TEMP_PASSWORD = re.compile(r'id="temp-password">([^<]+)<')


def make_admin(prefix: str = "adm", **extra: Any) -> User:
    return make_user("Admin", prefix=prefix, totp=True, **extra)


def admin_client(admin: User, **kwargs: Any) -> Client:
    return signed_in_client(admin, raise_request_exception=False, **kwargs)


def confirm_url(target: User, action: str) -> str:
    return f"/manage/users/{target.pk}/confirm/{action}"


def confirm_token(client: Client, target: User, action: str) -> str:
    """GET the confirmation page (API-047) and return its ``confirm_token``."""
    page = client.get(confirm_url(target, action))
    assert page.status_code == 200, page.status_code
    match = CONFIRM_TOKEN.search(page.content.decode())
    assert match is not None and match.group(1)
    return match.group(1)


def act(client: Client, target: User | int, action: str, token: str | None, **extra: str) -> Any:
    """POST an action endpoint with the given ``confirm_token`` (None sends no token field)."""
    pk = target.pk if isinstance(target, User) else target
    data = dict(extra)
    if token is not None:
        data["confirm_token"] = token
    return client.post(f"/manage/users/{pk}/{action}", data)


def shown_password(response: Any) -> str:
    match = TEMP_PASSWORD.search(response.content.decode())
    assert match is not None, "the temporary password page was not shown"
    return match.group(1)


def token_rows(admin: User, purpose: str | None = None) -> int:
    rows = ActionToken.objects.filter(user_id=admin.pk)
    return (rows if purpose is None else rows.filter(purpose=purpose)).count()


def audit_count(action: str | None = None) -> int:
    rows = AuditLog.objects.all() if action is None else AuditLog.objects.filter(action=action)
    return rows.count()


def run_in_parallel(jobs: list[Any]) -> list[Any]:
    """Run each job in its own thread at the same moment; return their results in order."""
    barrier = threading.Barrier(len(jobs))
    results: list[Any] = [None] * len(jobs)

    def work(index: int) -> None:
        try:
            barrier.wait(timeout=10)
            results[index] = jobs[index]()
        finally:
            connections.close_all()

    threads = [threading.Thread(target=work, args=(i,)) for i in range(len(jobs))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return results


def rendezvous(real: Any, parties: int = 2) -> Any:
    """Wrap ``real`` so that every caller waits until ``parties`` callers have arrived.

    Used to make two requests pass their preconditions before either runs the next step, so a
    race is the one under test and not a matter of timing.
    """
    barrier = threading.Barrier(parties)

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        barrier.wait(timeout=10)
        return real(*args, **kwargs)

    return wrapper
