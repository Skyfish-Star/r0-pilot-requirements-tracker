"""Login, code step, logout, password, enrolment and end-other-sessions views (API-003 to API-008).

Check order (software design, "Status order and silent cases"): authentication, then policy,
then input validation. The login page is public, so its order is: address throttle, form, one
Argon2id verification under a slot. Messages are keys of ``tracker.messages``; no text takes a
value from the request.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

from cryptography.fernet import InvalidToken
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse, HttpResponseNotAllowed, HttpResponseRedirect
from django.shortcuts import render
from django.utils import timezone

import audit
from accounts import crypto, pending, recovery, throttle, totp
from accounts.backend import TrackerBackend
from accounts.codes import is_totp_code, normalise_code
from accounts.forms import CodeForm, LoginForm, PasswordChangeForm
from accounts.models import PendingLogin, User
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
from tracker.errors import ConflictError, handler400
from tracker.messages import text_for

logger = logging.getLogger("tracker.accounts")

LOGIN_FAILED = "msg.login_failed"
CODE_FAILED = "msg.code_failed"
TOO_MANY = "msg.too_many"
ENROL_PATH = "/account/mfa/enrol"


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
    # The reasons of the query string are confirmations (role "status"); a failed login and a
    # throttle are errors (role "alert"). Both keys are always set, so the ``?notice=`` text of
    # the context processor never shows on this page.
    is_error = message_key in (LOGIN_FAILED, TOO_MANY)
    text = text_for(message_key)
    context = {
        "next": next_value,
        "notice_text": None if is_error else text,
        "error_text": text if is_error else None,
    }
    return _render(request, "accounts/login.html", context, status)


def login_view(request: HttpRequest) -> HttpResponse:
    """API-003: password step. An account with TOTP goes to the code step (API-004)."""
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
        # No session yet: a pending record (5 minutes, no privileges) waits for the code.
        token = pending.create(int(user.pk), timezone.now())
        query = f"?{urlencode({'next': next_value})}" if next_value != "/" else ""
        response = HttpResponseRedirect(f"/login/code{query}")
        pending.set_cookie(response, token)
        return response

    begin_session(request, user)
    audit.record("login_success", user, ("user", int(user.pk)))
    return HttpResponseRedirect(next_value)


def _code_page(
    request: HttpRequest, next_value: str, message_key: str | None, status: int = 200
) -> HttpResponse:
    context = {"next": next_value, "message": text_for(message_key)}
    response = _render(request, "accounts/login_code.html", context, status)
    response["Cache-Control"] = "no-store"
    return response


def _leave_code_step(record: PendingLogin, target: str) -> HttpResponse:
    """Delete the pending record and send the visitor to ``target`` without the cookie."""
    pending.delete(record)
    response = HttpResponseRedirect(target)
    pending.clear_cookie(response)
    return response


def _check_code(user: User, code: str, now: datetime) -> str | None:
    """Return ``"totp"`` or ``"recovery"`` when ``code`` is accepted, else None.

    A locked account is never verified (a right code must not open a locked account, and a
    failure while locked changes no counter). Six digits is a TOTP code: no HMAC is computed.
    Anything else is a recovery code: at most two HMACs (SEC-089).
    """
    if user.locked_until is not None and user.locked_until > now:
        return None
    if is_totp_code(code):
        try:
            secret = crypto.decrypt(user.totp_secret_enc)
        except InvalidToken:
            logger.error("a TOTP secret cannot be decrypted with the configured keys")
            return None
        step = totp.verify(secret, code, now.timestamp(), user.last_totp_step)
        if step is not None and totp.accept_step(user, step):
            return "totp"
        return None
    return "recovery" if recovery.verify_and_use(user, code, now) else None


def login_code_view(request: HttpRequest) -> HttpResponse:
    """API-004: the code step (TOTP or recovery code) for the holder of a pending record."""
    if (refused := _wrong_method(request, ["GET", "POST"])) is not None:
        return refused
    if request.user.is_authenticated:
        return HttpResponseRedirect("/")
    record = pending.find(request)
    if record is None:
        return HttpResponseRedirect("/login")  # SCR-002 without a pending record: SCR-001
    now = timezone.now()
    if record.expires_at <= now:
        return _leave_code_step(record, "/login?reason=login_timeout")
    source = request.POST if request.method == "POST" else request.GET
    next_value = safe_next(source.get("next"))
    if request.method == "GET":
        return _code_page(request, next_value, None)

    # The address throttle comes first, before any code is checked (SEC-005).
    if throttle.is_blocked(throttle.request_address(request), now):
        return _code_page(request, next_value, TOO_MANY, 429)
    form = CodeForm(request.POST)
    if not form.is_valid():  # a missing or over-long value: generic failure, nothing counted
        return _code_page(request, next_value, CODE_FAILED)
    user = User.objects.filter(pk=record.user_id).first()
    if user is None or not user.is_active or not user.has_totp:
        return _leave_code_step(record, "/login")
    method = _check_code(user, normalise_code(form.cleaned_data["code"]), now)
    if method is None:
        # A wrong TOTP or recovery code counts toward the lockout and the throttle (SEC-070).
        TrackerBackend.register_failure(request, user, now)
        return _code_page(request, next_value, CODE_FAILED)

    if user.failed_login_count or user.locked_until is not None:
        User.objects.filter(pk=user.pk).update(failed_login_count=0, locked_until=None)
    pending.delete(record)
    begin_session(request, user)
    audit.record(
        "login_success",
        user,
        ("user", int(user.pk)),
        detail=("recovery",) if method == "recovery" else None,
    )
    if method == "recovery":
        audit.record("recovery_code_used", user, ("user", int(user.pk)))
    response = HttpResponseRedirect(next_value)
    pending.clear_cookie(response)
    return response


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
    # A half-finished login of this account does not survive the change (DAT-009).
    PendingLogin.objects.filter(user_id=user.pk).delete()
    request.session.cycle_key()
    target = "/account/mfa/enrol" if user.must_enrol_mfa else "/"
    return HttpResponseRedirect(f"{target}?notice=pw_changed")


def _enrol_page(
    request: HttpRequest,
    *,
    message_key: str | None = None,
    codes: list[str] | None = None,
    status: int = 200,
) -> HttpResponse:
    """Render SCR-004: the start form, the secret with its QR, or the recovery codes (once)."""
    user: User = request.user
    context: dict[str, Any] = {
        "error_text": text_for(message_key),
        "forced_message": text_for("msg.must_enrol") if user.must_enrol_mfa else None,
        "codes": codes,
        "recovery_text": text_for("msg.recovery_once"),
    }
    if codes is None and user.totp_pending_enc is not None:
        secret = crypto.decrypt(user.totp_pending_enc)
        context["secret_text"] = totp.group(secret)
        context["qr"] = totp.qr_svg(totp.provisioning_uri(secret, user.login_name))
    response = _render(request, "accounts/enrol.html", context, status)
    response["Cache-Control"] = "no-store"  # the secret and the codes are never cached
    return response


@policy("enrol_mfa")
def enrol_mfa(request: HttpRequest) -> HttpResponse:
    """API-007: enrol an authenticator app. GET changes nothing (DC-010).

    POST ``step=start`` creates the pending secret only when none exists. POST ``step=confirm``
    verifies a code, moves the secret to its confirmed place and shows the 10 recovery codes once.
    """
    if (refused := _wrong_method(request, ["GET", "POST"])) is not None:
        return refused
    user: User = request.user
    if user.has_totp:
        raise ConflictError("already_enrolled")
    if request.method == "GET":
        return _enrol_page(request)

    step = request.POST.get("step")
    if step == "start":
        if user.totp_pending_enc is None:
            # Conditional, so a second request (or tab) never overwrites a pending secret.
            User.objects.filter(
                pk=user.pk, totp_pending_enc__isnull=True, totp_secret_enc__isnull=True
            ).update(totp_pending_enc=crypto.encrypt(totp.new_secret()))
        return HttpResponseRedirect(ENROL_PATH)
    if step != "confirm" or user.totp_pending_enc is None:
        return handler400(request)

    form = CodeForm(request.POST)
    matched = None
    if form.is_valid():
        pending_secret = crypto.decrypt(user.totp_pending_enc)
        matched = totp.verify(
            pending_secret,
            normalise_code(form.cleaned_data["code"]),
            timezone.now().timestamp(),
            None,
        )
    if matched is None:
        return _enrol_page(request, message_key="msg.enrol_code_wrong")
    # The accepted step is stored with the secret, so the confirming code cannot be replayed.
    secret_token = bytes(user.totp_pending_enc)
    confirmed = User.objects.filter(
        pk=user.pk, totp_secret_enc__isnull=True, totp_pending_enc=secret_token
    ).update(totp_secret_enc=secret_token, totp_pending_enc=None, last_totp_step=matched)
    if confirmed != 1:
        raise ConflictError("already_enrolled")
    user.totp_secret_enc, user.totp_pending_enc, user.last_totp_step = secret_token, None, matched
    codes = recovery.issue(user)
    audit.record("mfa_enrol", user, ("user", int(user.pk)))
    return _enrol_page(request, codes=codes)


@policy("end_other_sessions")
def end_other_sessions(request: HttpRequest) -> HttpResponse:
    """API-008: delete every other session of the user; the current one stays (REQ-071)."""
    if (refused := _wrong_method(request, ["POST"])) is not None:
        return refused
    user: User = request.user
    revoke_others(user, request.session.session_key)
    audit.record("sessions_end_others", user, ("user", int(user.pk)))
    return HttpResponseRedirect("/?notice=others_ended")
