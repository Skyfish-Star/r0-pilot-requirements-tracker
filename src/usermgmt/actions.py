"""Admin row actions with a confirmation step (API-025 to API-030, API-047; MOD-005, MOD-010).

SCR-017 (API-047) names the target and issues a single-use ``confirm_token`` bound to the Admin,
the action and the target. Disable, reset password, reset MFA and anonymise consume it.

Order rule of every token endpoint (DC-016): authentication and policy, object lookup (404), then
every precondition (own account, last enabled Admin, account state, the ``confirmation`` tick, a
busy hash slot) and each refusal is a returned 400, 403 or 429 with the token still in the table.
Only then ``consume_token`` runs, directly before the change and in the same transaction; after it
every failure is an exception, so ``ATOMIC_REQUESTS`` rolls back and the token is restored
(DC-016, DC-001). The preconditions are one function, used by API-047 and by the POSTs, so the
confirmation page and the action cannot disagree (SD-05).

A refusal that names the caller's own account (reset password, reset MFA) is a 403 with an
``access_denied`` entry, written after the transaction by the 403 handler (SD-02, SEC-012,
SEC-100). Every success of the Admin actions is a 302 to the list with ``notice=user_updated``,
except the password reset, which answers with the password page and never redirects (API-027).
"""

from __future__ import annotations

from typing import Final

from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.utils import timezone

import audit
from accounts.models import PendingLogin, User
from accounts.passwords import generate_temp_password, hash_password
from accounts.services import reset_mfa
from accounts.slots import SlotsBusy
from policy.decorators import policy
from privacy import anonymise
from sessions_app.service import revoke_all
from sessions_app.tokens import consume_token, issue_token
from tracker.errors import DENIAL_ATTRIBUTE, MESSAGES, handler404, is_htmx, render_error
from tracker.messages import text_for
from usermgmt.common import UPDATED_REDIRECT, echo_token, find_target, wrong_method
from usermgmt.guard import last_admin_guard
from usermgmt.views import TEMP_PASSWORD_LIFETIME

# The four confirmed actions: purpose of the token (also the last part of the URLs), page heading
# and button text of SCR-017.
CONFIRM_TEXT: Final = {
    "disable": ("Confirm: Disable account", "Confirm disable"),
    "reset-password": ("Confirm: Reset password", "Confirm reset password"),
    "reset-mfa": ("Confirm: Reset MFA", "Confirm reset MFA"),
    "anonymise": ("Confirm: Anonymise account", "Confirm anonymise"),
}
OWN_ACCOUNT_REFUSED: Final = frozenset({"reset-password", "reset-mfa"})


def _message(key: str) -> str:
    return text_for(key) or ""


def _refuse_own_account(request: HttpRequest, target: User) -> None:
    """403 with an ``access_denied`` entry (written by the 403 handler after the rollback)."""
    setattr(request, DENIAL_ATTRIBUTE, ("user", int(target.pk)))
    raise PermissionDenied


def _precondition_refusal(request: HttpRequest, target: User, action: str) -> HttpResponse | None:
    """The refusals shared by API-047 and the action itself; None when all preconditions hold."""
    if action in OWN_ACCOUNT_REFUSED:
        if target.pk == request.user.pk:
            _refuse_own_account(request, target)
        if target.anonymised:  # no credentials left to reset (ck_user_anonymised)
            return render_error(request, 400, MESSAGES["msg.err_400"])
    elif action == "disable":
        # Locks the enabled Admin rows first, then counts the rest (DC-015); the caller is inside
        # the request transaction (ATOMIC_REQUESTS).
        if last_admin_guard(int(target.pk)):
            return render_error(request, 400, _message("msg.last_admin"))
    elif action == "anonymise" and (target.is_enabled or target.anonymised):
        return render_error(request, 400, _message("msg.anon_refused"))
    return None


def _confirm_page(
    request: HttpRequest,
    target: User,
    action: str,
    token: str,
    *,
    banner: str | None = None,
    status: int = 200,
) -> HttpResponse:
    heading, button = CONFIRM_TEXT[action]
    context = {
        "target": target,
        "action": action,
        "heading": heading,
        "button": button,
        "post_url": f"/manage/users/{target.pk}/{action}",
        "token": token,
        "banner": banner,
    }
    response = render(request, "usermgmt/confirm.html", context, status=status)
    response["Cache-Control"] = "no-store"
    return response


@policy("manage_users")
def user_confirm(request: HttpRequest, user_id: int, action: str) -> HttpResponse:
    """API-047: check the preconditions, issue the confirm token and show SCR-017."""
    if (refused := wrong_method(request, ["GET"])) is not None:
        return refused
    target = find_target(user_id)
    if target is None or action not in CONFIRM_TEXT:
        return handler404(request)
    if (refusal := _precondition_refusal(request, target, action)) is not None:
        return refusal  # no token is issued
    token = issue_token(request.user, action, int(target.pk))
    return _confirm_page(request, target, action, token)


def _redirect_updated() -> HttpResponse:
    return HttpResponseRedirect(UPDATED_REDIRECT)


@policy("manage_users")
def user_disable(request: HttpRequest, user_id: int) -> HttpResponse:
    """API-025: disable an account and end its sessions; items stay (REQ-037, REQ-038)."""
    if (refused := wrong_method(request, ["POST"])) is not None:
        return refused
    admin: User = request.user
    target = find_target(user_id)
    if target is None:
        return handler404(request)
    if (refusal := _precondition_refusal(request, target, "disable")) is not None:
        return refusal
    consume_token(admin, "disable", int(target.pk), request.POST.get("confirm_token"))
    User.objects.filter(pk=target.pk).update(is_enabled=False)
    revoke_all(target)
    audit.record("user_disable", admin, ("user", int(target.pk)))
    if target.pk == admin.pk:
        request.session.flush()  # the row is gone; do not let the session middleware save it
    return _redirect_updated()


@policy("manage_users")
def user_enable(request: HttpRequest, user_id: int) -> HttpResponse:
    """API-026: re-enable a disabled account; an anonymised one is refused (REQ-047, SEC-065)."""
    if (refused := wrong_method(request, ["POST"])) is not None:
        return refused
    target = find_target(user_id)
    if target is None:
        return handler404(request)
    if target.anonymised:
        return render_error(request, 400, _message("msg.enable_anonymised"))
    if target.is_enabled:
        return _redirect_updated()  # nothing to change, nothing to record
    User.objects.filter(pk=target.pk).update(is_enabled=True)
    audit.record("user_enable", request.user, ("user", int(target.pk)))
    return _redirect_updated()


@policy("manage_users")
def user_reset_password(request: HttpRequest, user_id: int) -> HttpResponse:
    """API-027: a new temporary password, shown once on the response (REQ-039, REQ-063, SEC-100)."""
    if (refused := wrong_method(request, ["POST"])) is not None:
        return refused
    admin: User = request.user
    target = find_target(user_id)
    if target is None:
        return handler404(request)
    if (refusal := _precondition_refusal(request, target, "reset-password")) is not None:
        return refusal
    temporary = generate_temp_password()
    try:
        password_hash = hash_password(temporary)
    except SlotsBusy:
        return render_error(request, 429, _message("msg.too_many"))
    consume_token(admin, "reset-password", int(target.pk), request.POST.get("confirm_token"))
    User.objects.filter(pk=target.pk).update(
        password=password_hash,
        must_change_password=True,
        temp_password_expires_at=timezone.now() + TEMP_PASSWORD_LIFETIME,
    )
    revoke_all(target)
    PendingLogin.objects.filter(user_id=target.pk).delete()
    audit.record("password_reset", admin, ("user", int(target.pk)))
    # The only place this password is rendered: this response (SCR-013), never stored readable.
    context = {
        "display_name": target.display_name,
        "login_name": target.login_name,
        "password": temporary,
        "once_text": _message("msg.temp_once"),
    }
    response = render(request, "usermgmt/password_shown.html", context)
    response["Cache-Control"] = "no-store"
    return response


@policy("manage_users")
def user_reset_mfa(request: HttpRequest, user_id: int) -> HttpResponse:
    """API-028: remove TOTP and recovery codes, end the sessions (REQ-051, SEC-012, SEC-080)."""
    if (refused := wrong_method(request, ["POST"])) is not None:
        return refused
    admin: User = request.user
    target = find_target(user_id)
    if target is None:
        return handler404(request)
    if (refusal := _precondition_refusal(request, target, "reset-mfa")) is not None:
        return refusal
    consume_token(admin, "reset-mfa", int(target.pk), request.POST.get("confirm_token"))
    reset_mfa(target, admin)
    return _redirect_updated()


@policy("manage_users")
def user_unlock(request: HttpRequest, user_id: int) -> HttpResponse:
    """API-029: clear the failure counter and the lock time (REQ-042); no confirmation."""
    if (refused := wrong_method(request, ["POST"])) is not None:
        return refused
    target = find_target(user_id)
    if target is None:
        return handler404(request)
    User.objects.filter(pk=target.pk).update(failed_login_count=0, locked_until=None)
    audit.record("account_unlock", request.user, ("user", int(target.pk)))
    return _redirect_updated()


@policy("manage_users")
def user_anonymise(request: HttpRequest, user_id: int) -> HttpResponse:
    """API-030: anonymise a disabled account; cannot be undone (REQ-043, REQ-044, SEC-060)."""
    if (refused := wrong_method(request, ["POST"])) is not None:
        return refused
    admin: User = request.user
    target = find_target(user_id)
    if target is None:
        return handler404(request)
    if (refusal := _precondition_refusal(request, target, "anonymise")) is not None:
        return refusal
    if request.POST.get("confirmation") != "yes":
        # The page is shown again with the same token, which stays valid (DC-016).
        text = _message("msg.confirm_tick")
        if is_htmx(request):
            return render_error(request, 400, text)
        token = echo_token(request.POST.get("confirm_token"))
        return _confirm_page(request, target, "anonymise", token, banner=text, status=400)
    consume_token(admin, "anonymise", int(target.pk), request.POST.get("confirm_token"))
    anonymise(target, admin)
    return _redirect_updated()
