"""What ``post_restore`` may replay after a restore (MOD-011, ADR-009, SEC-058, SEC-085, SEC-093).

A restored ``tracker`` is older than ``tracker_audit`` and the ledger, which a normal restore
leaves alone. The audit log is **not trusted**: the ``app`` account can insert rows (TM-018), so
every item here is applied only after the operator confirms the printed list, and a forged row can
at worst appear on that list.

Only events that take rights away are replayable:

- ``user_disable``: disable the account;
- ``mfa_reset`` and ``mfa_reset_operator``: remove the TOTP secret and the recovery codes;
- ``password_reset``: force a password change at the next login;
- ``recovery_code_used``: mark the account's unused recovery codes used (the audit entry does not
  say which code was spent, so the only way to refuse the spent one is to refuse all of them);
- a ledger line: disable if needed, then anonymise (the ledger, not the audit log, is the authority
  for an anonymisation).

Never replayed, listed with the reason: ``user_enable`` (a re-enable) and ``role_change`` (the
audit entry holds no role value, so a demotion cannot be told from a promotion; ``DETAIL_NAMES``
allows field names only). ``plan`` is pure, so the rules are tested without a database.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Final

from django.utils import timezone

import audit
from accounts.models import RecoveryCode, User
from accounts.services import reset_mfa
from audit.writer import OPERATOR
from privacy import anonymise
from sessions_app.service import revoke_all

DISABLE: Final = "disable"
MFA_RESET: Final = "mfa_reset"
PW_RESET: Final = "password_reset"
RECOVERY_USED: Final = "recovery_code_used"
ANONYMISE: Final = "anonymise"
ROLE_CHANGE: Final = "role_change"
ENABLE: Final = "enable"

# The order in which confirmed items are applied: an account is disabled before it is anonymised.
ORDER: Final = (DISABLE, MFA_RESET, PW_RESET, RECOVERY_USED, ANONYMISE)

_REPLAYABLE_ACTIONS: Final = {
    "user_disable": DISABLE,
    "mfa_reset": MFA_RESET,
    "mfa_reset_operator": MFA_RESET,
    "password_reset": PW_RESET,
    "recovery_code_used": RECOVERY_USED,
}
_NEVER_ACTIONS: Final = {
    "user_enable": (ENABLE, "never replayed: a re-enable gives rights"),
    "role_change": (
        ROLE_CHANGE,
        "not replayable: the audit entry holds no role, so a demotion cannot be told from a "
        "promotion; set the role by hand if it is right",
    ),
    "anonymise": (
        ANONYMISE,
        "not replayable from the audit log; an anonymisation is applied only from the ledger",
    ),
}

_ACTION_TEXT: Final = {
    DISABLE: "disable the account",
    MFA_RESET: "remove the authenticator and the recovery codes",
    PW_RESET: "force a password change at the next login",
    RECOVERY_USED: "mark the unused recovery codes used",
    ANONYMISE: "disable if needed, then anonymise the account",
}


@dataclass(frozen=True)
class Account:
    """The state of an account in the restored data, as far as the rules need it."""

    role: str
    enabled: bool
    anonymised: bool

    def describe(self) -> str:
        if self.anonymised:
            return f"role {self.role}, anonymised"
        return f"role {self.role}, {'enabled' if self.enabled else 'disabled'}"


@dataclass(frozen=True)
class Item:
    """One line of the list the operator confirms."""

    kind: str
    user_id: int
    replayable: bool
    source: str  # "audit 12, 15" or "ledger 2026-11-24T10:00:00Z"
    note: str  # what applying does, or why it is not applied

    def text(self) -> str:
        what = "will " + self.note if self.replayable else self.note
        return f"{self.kind} account {self.user_id} ({self.source}): {what}"


def plan(
    events: Iterable[tuple[int, str, str, str | None, int | None]],
    ledger_lines: Iterable[tuple[int, str]],
    accounts: Mapping[int, Account],
) -> list[Item]:
    """The items to put to the operator, in the order they are applied.

    ``events`` are ``(id, action, outcome, target_type, target_id)`` of the audit entries newer
    than the backup; ``ledger_lines`` are ``(user_id, date)``; ``accounts`` holds the restored
    state of the accounts they name. A ledger line is listed whenever its account is not
    anonymised in the database, whatever its date: that is the case that closes the gate
    (``ledger_review``), and the operator must see every such line before it opens again.
    """
    grouped: dict[tuple[str, int], list[int]] = {}
    never: dict[tuple[str, int], tuple[list[int], str]] = {}
    for event_id, action, outcome, target_type, target_id in events:
        if outcome != "success" or target_type != "user" or target_id is None:
            continue
        if action in _REPLAYABLE_ACTIONS:
            grouped.setdefault((_REPLAYABLE_ACTIONS[action], target_id), []).append(event_id)
        elif action in _NEVER_ACTIONS:
            kind, reason = _NEVER_ACTIONS[action]
            never.setdefault((kind, target_id), ([], reason))[0].append(event_id)

    items: list[Item] = []
    for (kind, user_id), ids in grouped.items():
        source = "audit " + ", ".join(str(number) for number in ids)
        account = accounts.get(user_id)
        if account is None:
            items.append(Item(kind, user_id, False, source, "no such account in the restored data"))
        elif account.anonymised:
            items.append(Item(kind, user_id, False, source, "nothing to do: already anonymised"))
        elif kind == DISABLE and not account.enabled:
            items.append(Item(kind, user_id, False, source, "nothing to do: already disabled"))
        else:
            items.append(Item(kind, user_id, True, source, _ACTION_TEXT[kind]))
    for (kind, user_id), (ids, reason) in never.items():
        source = "audit " + ", ".join(str(number) for number in ids)
        items.append(Item(kind, user_id, False, source, reason))

    for user_id, date in ledger_lines:
        account = accounts.get(user_id)
        if account is not None and account.anonymised:
            continue  # the database and the ledger agree
        source = f"ledger {date}"
        if account is None:
            note = "no such account in the restored data"
            items.append(Item(ANONYMISE, user_id, False, source, note))
        else:
            items.append(Item(ANONYMISE, user_id, True, source, _ACTION_TEXT[ANONYMISE]))

    rank = {kind: number for number, kind in enumerate(ORDER)}
    return sorted(items, key=lambda item: (rank.get(item.kind, len(ORDER)), item.user_id))


def _disable(user: User) -> None:
    if user.is_enabled:
        User.objects.filter(pk=user.pk).update(is_enabled=False)
        revoke_all(user)
        audit.record("user_disable", OPERATOR, ("user", int(user.pk)))


def apply(item: Item) -> bool:
    """Apply one confirmed item in the caller's transaction; False if the account is gone."""
    user = User.objects.select_for_update().filter(pk=item.user_id).first()
    if user is None:
        return False
    target = ("user", int(user.pk))
    if item.kind == DISABLE:
        _disable(user)
    elif item.kind == MFA_RESET:
        reset_mfa(user, OPERATOR)
    elif item.kind == PW_RESET:
        User.objects.filter(pk=user.pk).update(
            must_change_password=True, temp_password_expires_at=None
        )
        revoke_all(user)
        audit.record("password_reset", OPERATOR, target)
    elif item.kind == RECOVERY_USED:
        RecoveryCode.objects.filter(user_id=user.pk, used_at__isnull=True).update(
            used_at=timezone.now()
        )
        audit.record("recovery_code_used", OPERATOR, target)
    elif item.kind == ANONYMISE:
        _disable(user)
        user.refresh_from_db()
        if not user.anonymised:
            anonymise(user, OPERATOR, append_to_ledger=False)
    else:  # pragma: no cover - plan() never marks another kind replayable
        raise ValueError("unknown replay item")
    return True
