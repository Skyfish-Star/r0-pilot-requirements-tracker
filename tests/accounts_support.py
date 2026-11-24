"""Shared helpers of the INC-03 account tests: users, signed-in clients, a fake breach service.

Every value is generated; nothing here is a real credential or personal data. Hashing is real
(Argon2id, the production parameters), but the hash of the shared test password is computed once.
The breach service is a fake connection class, so no test reaches the real service.
"""

from __future__ import annotations

import functools
import hashlib
import re
import secrets
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pyotp
from django.test import Client

from accounts import crypto
from accounts import totp as totp_module
from accounts.models import User
from accounts.passwords import hash_password
from sessions_app.store import SessionStore
from tracker.messages import TEXT


class HttpsClient(Client):
    """A test client whose every request is HTTPS, so the real SECURE_SSL_REDIRECT, the Secure
    session cookie and the CSRF origin check of the production settings are exercised."""

    def generic(self, method: str, path: str, *args: Any, **kwargs: Any) -> Any:
        kwargs["secure"] = True
        return super().generic(method, path, *args, **kwargs)


@functools.cache
def shared_password() -> str:
    """One generated password for the whole test run (never a real one)."""
    return "T" + secrets.token_urlsafe(24)


@functools.cache
def shared_hash() -> str:
    return hash_password(shared_password())


def new_password() -> str:
    return "N" + secrets.token_urlsafe(24)


def make_user(
    role: str = "Reporter",
    *,
    prefix: str = "user",
    password_hash: str | None = None,
    must_change_password: bool = False,
    is_enabled: bool = True,
    totp: bool = False,
    temp_password_expires_at: Any = None,
    **extra: Any,
) -> User:
    """Create an account with a generated login name and the shared test password."""
    name = f"{prefix}_{secrets.token_hex(4)}"
    return User.objects.create(
        login_name=name,
        display_name=f"Display {name}",
        role=role,
        is_enabled=is_enabled,
        must_change_password=must_change_password,
        temp_password_expires_at=temp_password_expires_at,
        password=password_hash if password_hash is not None else shared_hash(),
        totp_secret_enc=crypto.encrypt(totp_module.new_secret()) if totp else None,
        **extra,
    )


def new_client(**kwargs: Any) -> Client:
    return HttpsClient(**kwargs)


def session_for(user: User) -> str:
    """Create a signed-in server-side session row for ``user``; return its key."""
    store = SessionStore()
    store.create()
    store["uid"] = int(user.pk)
    store["login_at"] = int(time.time())
    store.save()
    key = store.session_key
    assert key is not None
    return key


def signed_in_client(user: User, *, key: str | None = None, **kwargs: Any) -> Client:
    client = new_client(**kwargs)
    client.cookies["__Host-sessionid"] = key if key is not None else session_for(user)
    return client


def csrf_token_of(body: str) -> str:
    match = re.search(r'<meta name="csrf-token" content="([^"]+)">', body)
    assert match is not None
    return match.group(1)


def post_with_csrf(
    client: Client, path: str, token: str, data: dict[str, str] | None = None
) -> Any:
    payload = {"csrfmiddlewaretoken": token, **(data or {})}
    return client.post(path, payload, HTTP_ORIGIN="https://testserver")


def notice_area(body: str) -> str:
    match = re.search(r'<div id="notice-area"[^>]*>(.*?)</div>', body, re.S)
    assert match is not None
    return match.group(1)


def without_csrf(body: str) -> str:
    """The page with every CSRF token removed, for byte comparison of two responses."""
    body = re.sub(r'(name="csrfmiddlewaretoken" value=")[^"]+', r"\1", body)
    return re.sub(r'(name="csrf-token" content=")[^"]+', r"\1", body)


def text(key: str) -> str:
    return TEXT[key]


class FakeBreachService:
    """Stands in for ``http.client.HTTPSConnection`` in ``accounts.passwords``.

    ``body`` is the range answer, ``error`` an exception raised by the request (a timeout, for
    example), ``status`` the HTTP status. ``requests`` records ``(host, path, headers, timeout)``.
    """

    def __init__(self) -> None:
        self.body = ""
        self.status = 200
        self.error: BaseException | None = None
        self.requests: list[tuple[str, str, dict[str, str], float]] = []

    def connection_class(self) -> Any:
        service = self

        class FakeConnection:
            def __init__(self, host: str, timeout: float = 0, context: Any = None) -> None:
                self.host = host
                self.timeout = timeout

            def request(
                self, method: str, path: str, headers: dict[str, str] | None = None
            ) -> None:
                assert method == "GET"
                service.requests.append((self.host, path, dict(headers or {}), self.timeout))
                if service.error is not None:
                    raise service.error

            def getresponse(self) -> Any:
                class Response:
                    status = service.status

                    def read(self, limit: int = -1) -> bytes:
                        return service.body.encode("ascii")

                return Response()

            def close(self) -> None:
                return None

        return FakeConnection


def sha1_upper(password: str) -> str:
    """The upper-case SHA-1 hex of a password: the key the range API is queried with."""
    digest = hashlib.sha1(password.encode(), usedforsecurity=False)  # nosemgrep
    return digest.hexdigest().upper()


class Clock:
    """A frozen clock for ``timezone.now``: tests advance it instead of waiting."""

    def __init__(self) -> None:
        self.current = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs: float) -> None:
        self.current += timedelta(**kwargs)

    def epoch(self) -> float:
        return self.current.timestamp()


def secret_of(user: User) -> str:
    """The plain TOTP secret of a user created with ``totp=True`` (generated, never real)."""
    user.refresh_from_db()
    assert user.totp_secret_enc is not None
    return crypto.decrypt(user.totp_secret_enc)


def code_at(secret: str, step: int) -> str:
    """The valid six-digit code of a given TOTP step."""
    return pyotp.TOTP(secret).generate_otp(step)


def current_code(secret: str, clock: Clock, offset: int = 0) -> str:
    """The valid code of the clock's step plus ``offset``."""
    return code_at(secret, totp_module.step_at(clock.epoch()) + offset)


def wrong_code(secret: str, clock: Clock) -> str:
    """A six-digit code that is wrong in every step of the window."""
    valid = {current_code(secret, clock, offset) for offset in (-1, 0, 1)}
    return next(f"{n:06d}" for n in range(1, 1000) if f"{n:06d}" not in valid)
