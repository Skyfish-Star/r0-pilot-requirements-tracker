"""Admin user list, create form and role change (API-022, API-023, API-024; MOD-005).

The confirmation pages and the other row actions are in ``usermgmt.actions`` (INC-06).

Every view declares ``@policy("manage_users")`` and never tests a role itself. Check order
(software design, "Status order and silent cases"): authentication, policy (403), object lookup
(404), input validation, then the token and the change. For API-023 the order rule DC-016 holds:
the form and the uniqueness pre-check are answered as a 200 before ``consume_token`` runs, so the
token is intact and the re-rendered form carries the same ``form_token``; ``consume_token`` is
called last, in a savepoint shared with the insert, so a duplicate-key race restores the token.
A temporary password is rendered only in the POST response of API-023 (SCR-013), never stored in
readable form, logged or put in a notice.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Final

from django.db import IntegrityError, transaction
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.utils import timezone

import audit
from accounts.models import User
from accounts.passwords import generate_temp_password, hash_password
from accounts.slots import SlotsBusy
from audit.codes import ROLE_DETAILS
from policy.decorators import policy
from sessions_app.tokens import (
    PURPOSE_CONFLICT_CODES,
    consume_token,
    issue_token,
    token_is_live,
)
from tracker.errors import ConflictError, handler404, render_error
from tracker.messages import text_for
from usermgmt.common import UPDATED_REDIRECT, echo_token, wrong_method
from usermgmt.forms import ROLE_CHOICES, RoleForm, UserCreateForm
from usermgmt.guard import last_admin_guard

TEMP_PASSWORD_LIFETIME: Final = timedelta(hours=24)
DUPLICATE_KEY_ERROR: Final = 1062  # MariaDB ER_DUP_ENTRY

_FIELD_MESSAGES: Final = {
    "login_name": "msg.loginname_invalid",
    "display_name": "msg.displayname_invalid",
    "role": "msg.role_invalid",
}


def _state_text(user: User, now: Any) -> str:
    """The "State" column of SCR-011: Enabled, Disabled, Locked, Disabled and anonymised."""
    if user.anonymised:
        return "Disabled and anonymised"
    if not user.is_enabled:
        return "Disabled"
    if user.locked_until is not None and user.locked_until > now:
        return "Locked"
    return "Enabled"


def _row(account: User, now: Any, caller_id: Any) -> dict[str, Any]:
    state = _state_text(account, now)
    return {
        "id": account.pk,
        "display_name": account.display_name,
        "login_name": account.login_name,
        "role": account.role,
        "state": state,
        "mfa": "Enrolled" if account.has_totp else "Not enrolled",
        "is_self": account.pk == caller_id,
        "is_enabled": account.is_enabled,
        "anonymised": account.anonymised,
        "locked": state == "Locked",
    }


@policy("manage_users")
def user_list(request: HttpRequest) -> HttpResponse:
    """API-022: the list of all accounts (never empty: the caller is in it)."""
    if (refused := wrong_method(request, ["GET"])) is not None:
        return refused
    now = timezone.now()
    rows = [
        _row(account, now, request.user.pk)
        for account in User.objects.order_by("display_name", "pk")
    ]
    context = {"rows": rows, "roles": [value for value, _ in ROLE_CHOICES]}
    return render(request, "usermgmt/list.html", context)


def login_name_taken(login_name: str) -> bool:
    """The uniqueness pre-check (REQ-065); the column collation ignores case."""
    return bool(User.objects.filter(login_name=login_name).exists())


def _create_page(
    request: HttpRequest,
    *,
    token: str,
    values: dict[str, str] | None = None,
    errors: dict[str, str] | None = None,
    banner: str | None = None,
    status: int = 200,
) -> HttpResponse:
    context = {
        "token": token,
        "values": values or {},
        "errors": {name: text_for(key) for name, key in (errors or {}).items()},
        "banner": text_for(banner),
        "roles": [value for value, _ in ROLE_CHOICES],
    }
    response = render(request, "usermgmt/create.html", context, status=status)
    response["Cache-Control"] = "no-store"
    if status == 429:
        response["Retry-After"] = "60"
    return response


def _is_duplicate_key(error: IntegrityError) -> bool:
    return bool(error.args) and error.args[0] == DUPLICATE_KEY_ERROR


@policy("manage_users")
def user_create(request: HttpRequest) -> HttpResponse:
    """API-023: GET issues the form token; POST validates, consumes the token last, creates."""
    if (refused := wrong_method(request, ["GET", "POST"])) is not None:
        return refused
    admin: User = request.user
    if request.method == "GET":
        return _create_page(request, token=issue_token(admin, "new_user"))

    token = request.POST.get("form_token")
    # D-14 (UAT step 12, TC-216, SCR-013): a reloaded result page resends a used token. Answer it
    # with the 409 text before the form checks, or the now-taken name hides it. Read-only, so a
    # valid token is not used up by a validation error (DC-016).
    if not token_is_live(admin, "new_user", None, token):
        raise ConflictError(PURPOSE_CONFLICT_CODES["new_user"])
    echoed = echo_token(token)
    form = UserCreateForm(request.POST)
    values = {
        "login_name": request.POST.get("login_name", "")[:64],
        "display_name": request.POST.get("display_name", "")[:100],
        "role": request.POST.get("role", "")[:10],
    }
    if not form.is_valid():
        errors = {name: _FIELD_MESSAGES[name] for name in form.errors}
        return _create_page(request, token=echoed, values=values, errors=errors)
    data = form.cleaned_data
    if login_name_taken(data["login_name"]):
        return _create_page(
            request, token=echoed, values=values, errors={"login_name": "msg.login_used"}
        )

    # Everything that can refuse comes before the consume (DC-016). A busy hash slot is a 429.
    temporary = generate_temp_password()
    try:
        password_hash = hash_password(temporary)
    except SlotsBusy:
        return _create_page(request, token=echoed, values=values, banner="msg.too_many", status=429)

    try:
        # The consume and the insert share one savepoint: a duplicate-key error from a race
        # rolls both back, so the token is restored before the form is re-rendered.
        with transaction.atomic():
            consume_token(admin, "new_user", None, token)
            created = User.objects.create(
                login_name=data["login_name"],
                display_name=data["display_name"],
                role=data["role"],
                is_enabled=True,
                must_change_password=True,
                temp_password_expires_at=timezone.now() + TEMP_PASSWORD_LIFETIME,
                password=password_hash,
            )
    except IntegrityError as error:
        if not _is_duplicate_key(error):
            raise
        return _create_page(
            request, token=echoed, values=values, errors={"login_name": "msg.login_used"}
        )
    audit.record("user_create", admin, ("user", int(created.pk)))

    # The only place the temporary password is rendered: this response (SCR-013).
    context = {
        "display_name": created.display_name,
        "login_name": created.login_name,
        "password": temporary,
        "once_text": text_for("msg.temp_once"),
    }
    response = render(request, "usermgmt/password_shown.html", context)
    response["Cache-Control"] = "no-store"
    return response


@policy("manage_users")
def user_role(request: HttpRequest, user_id: int) -> HttpResponse:
    """API-024: change a role; the last enabled Admin cannot be demoted (REQ-038)."""
    if (refused := wrong_method(request, ["POST"])) is not None:
        return refused
    admin: User = request.user
    if not User.objects.filter(pk=user_id).exists():
        return handler404(request)
    form = RoleForm(request.POST)
    if not form.is_valid():
        return render_error(request, 400, text_for("msg.role_invalid") or "")
    new_role = form.cleaned_data["role"]

    # The guard locks the enabled Admin rows first and counts the remaining Admins from the locked
    # rows (DC-015); the target is read under its own lock after that. The change is made in the
    # same transaction. A refusal is returned before anything is written and writes no audit entry.
    if new_role != "Admin" and last_admin_guard(user_id):
        return render_error(request, 400, text_for("msg.last_admin") or "")
    target = User.objects.select_for_update().filter(pk=user_id).first()
    if target is None:
        return handler404(request)
    if target.role == new_role:
        return HttpResponseRedirect(UPDATED_REDIRECT)  # nothing to change, nothing to record
    User.objects.filter(pk=target.pk).update(role=new_role)
    audit.record(
        "role_change", admin, ("user", int(target.pk)), detail=[ROLE_DETAILS[new_role]]
    )  # the new role (CD-12)
    return HttpResponseRedirect(UPDATED_REDIRECT)
