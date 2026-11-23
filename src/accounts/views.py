"""Login, logout, password change and end-other-sessions views (API-003, API-005, API-006, API-008).

Check order (software design, "Status order and silent cases"): authentication, then policy,
then input validation. The login page is public, so its order is: address throttle, form, one
Argon2id verification under a slot. Messages are keys of ``tracker.messages``; no text takes a
value from the request.
"""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse, HttpResponseNotAllowed, HttpResponseRedirect
from django.shortcuts import render
from django.utils import timezone

import audit
from accounts import throttle
from accounts.backend import TrackerBackend
from accounts.forms import LoginForm, PasswordChangeForm
from accounts.models import User
from accounts.passwords import (
    BreachCheckUnavailable,
    BreachedPasswordValidator,
    check_length,
    hash_password,
    normalise,
    verify_password,
)
from accounts.slots import SlotsBusy
from policy.decorators import policy
from sessions_app.helpers import message_code, safe_next
from sessions_app.service import begin_session, revoke_others
from tracker.messages import text_for

LOGIN_FAILED = "msg.login_failed"
TOO_MANY = "msg.too_many"


def _wrong_method(request: HttpRequest, allowed: list[str]) -> HttpResponse | None:
    """405 with ``Allow`` for any other method (the Django method decorators are untyped)."""
    return None if request.method in allowed else HttpResponseNotAllowed(allowed)


def _render(
    request: HttpRequest, template: str, context: dict[str, Any], status: int = 200
) -> HttpResponse:
    response = render(request, template, context, status=status)
    if status == 429:
        response["Retry-After"] = "60"
    return response


def _login_page(
    request: HttpRequest, next_value: str, message_key: str | None, status: int = 200
) -> HttpResponse:
    context = {"next": next_value, "message": text_for(message_key)}
    return _render(request, "accounts/login.html", context, status)


def login_view(request: HttpRequest) -> HttpResponse:
    """API-003: password step. MFA accounts go to the code step (INC-04, API-004)."""
    if (refused := _wrong_method(request, ["GET", "POST"])) is not None:
        return refused
    if request.user.is_authenticated:
        return HttpResponseRedirect("/")
    source = request.POST if request.method == "POST" else request.GET
    next_value = safe_next(source.get("next"))
    if request.method == "GET":
        return _login_page(request, next_value, message_code("reason", request.GET.get("reason")))

    # 1. The address throttle, before any hashing and before the form is read (SEC-005).
    if throttle.is_blocked(throttle.request_address(request), timezone.now()):
        return _login_page(request, next_value, TOO_MANY, 429)
    # 2. A missing or over-long field gets the generic failure without hashing or counting.
    form = LoginForm(request.POST)
    if not form.is_valid():
        return _login_page(request, next_value, LOGIN_FAILED)
    # 3. One verification under a slot; both slots busy is a 429, never a wait (SEC-088).
    try:
        user = TrackerBackend().authenticate(
            request,
            login_name=form.cleaned_data["login_name"],
            password=form.cleaned_data["password"],
        )
    except SlotsBusy:
        return _login_page(request, next_value, TOO_MANY, 429)
    if user is None:
        return _login_page(request, next_value, LOGIN_FAILED)
    if user.has_totp:
        # The code step (pending-login record, /login/code) is built in INC-04. Until then an
        # account with TOTP is refused with the generic message, never signed in by the password.
        return _login_page(request, next_value, LOGIN_FAILED)

    begin_session(request, user)
    audit.record("login_success", user, ("user", int(user.pk)))
    return HttpResponseRedirect(next_value)


def logout_view(request: HttpRequest) -> HttpResponse:
    """API-005: delete the session row; the old cookie is worthless at once (SEC-076)."""
    if (refused := _wrong_method(request, ["POST"])) is not None:
        return refused
    request.session.flush()
    return HttpResponseRedirect("/login?reason=logged_out")


def _password_page(
    request: HttpRequest, message_key: str | None, status: int = 200
) -> HttpResponse:
    user = request.user
    context = {
        "forced": bool(user.must_change_password),
        "message": text_for(message_key),
        "forced_message": text_for("msg.must_change") if user.must_change_password else None,
    }
    return _render(request, "accounts/password.html", context, status)


@policy("change_own_password")
def change_password(request: HttpRequest) -> HttpResponse:
    """API-006: change the own password (voluntary, or forced by a temporary password)."""
    if (refused := _wrong_method(request, ["GET", "POST"])) is not None:
        return refused
    if request.method == "GET":
        return _password_page(request, None)
    user: User = request.user
    form = PasswordChangeForm(request.POST)
    if not form.is_valid():
        missing_current = "current_password" in form.errors
        return _password_page(
            request, "msg.pw_current_wrong" if missing_current else "msg.pw_length"
        )
    current = form.cleaned_data["current_password"]
    new = normalise(form.cleaned_data["new_password"])
    if new != normalise(form.cleaned_data["new_password2"]):
        return _password_page(request, "msg.pw_mismatch")
    try:
        check_length(new)
    except ValidationError:
        return _password_page(request, "msg.pw_length")

    # A throttled address or a locked account is refused before any hashing, with the 429 of
    # a busy slot (CD-05, SEC-004, SEC-005).
    now = timezone.now()
    if throttle.is_blocked(throttle.request_address(request), now) or (
        user.locked_until is not None and user.locked_until > now
    ):
        return _password_page(request, TOO_MANY, 429)
    # The current password is verified before any change (SEC-014). A wrong one counts like a
    # failed login: account counter, address throttle, audit (CD-05).
    try:
        current_ok, _ = verify_password(current, user.password)
    except SlotsBusy:
        return _password_page(request, TOO_MANY, 429)
    if not current_ok:
        TrackerBackend.register_failure(request, user, now)
        return _password_page(request, "msg.pw_current_wrong")

    # The breached-password check fails closed (SEC-002, ADR-012).
    try:
        BreachedPasswordValidator().validate(new)
    except ValidationError:
        return _password_page(request, "msg.pw_breached")
    except BreachCheckUnavailable:
        return _password_page(request, "msg.pw_check_down")

    try:
        new_hash = hash_password(new)
    except SlotsBusy:
        return _password_page(request, TOO_MANY, 429)
    user.password = new_hash
    user.must_change_password = False
    user.temp_password_expires_at = None  # ck_user_temp_expiry: only while the flag is set
    user.failed_login_count = 0  # a success resets the count (SEC-004)
    user.locked_until = None
    user.save(
        update_fields=[
            "password",
            "must_change_password",
            "temp_password_expires_at",
            "failed_login_count",
            "locked_until",
        ]
    )
    audit.record("password_change", user, ("user", int(user.pk)))
    # Every other session ends and the current key changes (SEC-020, SEC-018).
    revoke_others(user, request.session.session_key)
    request.session.cycle_key()
    target = "/account/mfa/enrol" if user.must_enrol_mfa else "/"
    return HttpResponseRedirect(f"{target}?notice=pw_changed")


@policy("end_other_sessions")
def end_other_sessions(request: HttpRequest) -> HttpResponse:
    """API-008: delete every other session of the user; the current one stays (REQ-071)."""
    if (refused := _wrong_method(request, ["POST"])) is not None:
        return refused
    user: User = request.user
    revoke_others(user, request.session.session_key)
    audit.record("sessions_end_others", user, ("user", int(user.pk)))
    return HttpResponseRedirect("/?notice=others_ended")
