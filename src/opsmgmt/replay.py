"""What ``post_restore`` may replay after a restore (MOD-011, ADR-009, SEC-058, SEC-085, SEC-093).

A restored ``tracker`` is older than ``tracker_audit`` and the ledger, which a normal restore
leaves alone. The audit log is **not trusted**: the ``app`` account can insert rows (TM-018), so
every item here is applied only after the operator confirms the printed list, and a forged row can
at worst appear on that list.

Only events that take rights away are replayable:

- ``user_disable``: disable the account;
- ``mfa_reset`` and ``mfa_reset_operator``: remove the TOTP secret and the recovery codes;
- ``role_change`` to a lower role (a demotion, CD-12): set that role;
- ``password_reset``: refuse the restored password (CD-20, SR-002): the reset took rights away, and
  the restored hash is the old password, so the account cannot sign in until an Admin resets its
  password again (API-027); ``post_restore`` prints that for each such account;
- ``recovery_code_used``: mark the account's unused recovery codes used (the audit entry does not
  say which code was spent, so the only way to refuse the spent one is to refuse all of them);
- a ledger line: disable if needed, then anonymise (the ledger, not the audit log, is the authority
  for an anonymisation).

Never replayed, listed with the reason: ``user_enable`` (a re-enable) and a ``role_change`` to a
higher role (a promotion). The ``role_change`` entry carries the new role (CD-12, the one detail
that is a value), so a demotion can be told from a promotion; when several role changes name one
account, the newest decides. An entry without a role (written before CD-12) is listed as not
replayable. ``plan`` is pure, so the rules are tested without a database.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Final

from django.utils import timezone

import audit
from accounts.models import RecoveryCode, User
from accounts.services import reset_mfa
from audit.codes import ROLE_DETAILS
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
DEMOTE: Final = "demote"

# The roles from the lowest to the highest right (REQ-019 to REQ-028).
ROLE_RANK: Final = {"Reporter": 0, "Triager": 1, "Admin": 2}
_ROLE_BY_DETAIL: Final = {name: role for role, name in ROLE_DETAILS.items()}

# The order in which confirmed items are applied: an account is disabled before it is anonymised.
ORDER: Final = (DISABLE, DEMOTE, MFA_RESET, PW_RESET, RECOVERY_USED, ANONYMISE)

_REPLAYABLE_ACTIONS: Final = {
    "user_disable": DISABLE,
    "mfa_reset": MFA_RESET,
    "mfa_reset_operator": MFA_RESET,
    "password_reset": PW_RESET,
    "recovery_code_used": RECOVERY_USED,
}
_NEVER_ACTIONS: Final = {
    "user_enable": (ENABLE, "never replayed: a re-enable gives rights"),
    "anonymise": (
        ANONYMISE,
        "not replayable from the audit log; an anonymisation is applied only from the ledger",
    ),
}

_ACTION_TEXT: Final = {
    DISABLE: "disable the account",
    MFA_RESET: "remove the authenticator and the recovery codes",
    PW_RESET: "refuse the restored password; the account then needs an Admin password reset",
    RECOVERY_USED: "mark the unused recovery codes used",
    ANONYMISE: "disable if needed, then anonymise the account",
    DEMOTE: "set the lower role",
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
    role: str | None = None  # the role a demotion sets

    def text(self) -> str:
        what = "will " + self.note if self.replayable else self.note
        return f"{self.kind} account {self.user_id} ({self.source}): {what}"


def _role_item(
    user_id: int, changes: list[tuple[int, str | None]], account: Account | None
) -> Item:
    """One item for the role changes of an account: the newest one decides (CD-12)."""
    changes = sorted(changes)
    source = "audit " + ", ".join(str(number) for number, _ in changes)
    role = _ROLE_BY_DETAIL.get(changes[-1][1] or "")
    if account is None:
        return Item(DEMOTE, user_id, False, source, "no such account in the restored data")
    if account.anonymised:
        return Item(DEMOTE, user_id, False, source, "nothing to do: already anonymised")
    if role is None:
        return Item(ROLE_CHANGE, user_id, False, source, "not replayable: the entry holds no role")
    if ROLE_RANK[role] > ROLE_RANK[account.role]:
        note = f"promotion to {role}: listed, never applied"
        return Item(ROLE_CHANGE, user_id, False, source, note)
    if ROLE_RANK[role] == ROLE_RANK[account.role]:
        return Item(ROLE_CHANGE, user_id, False, source, f"nothing to do: already {role}")
    return Item(DEMOTE, user_id, True, source, f"set the lower role {role}", role)


def plan(
    events: Iterable[tuple[int, str, str, str | None, int | None, str | None]],
    ledger_lines: Iterable[tuple[int, str]],
    accounts: Mapping[int, Account],
) -> list[Item]:
    """The items to put to the operator, in the order they are applied.

    ``events`` are ``(id, action, outcome, target_type, target_id, detail)`` of the audit entries
    newer than the backup; ``ledger_lines`` are ``(user_id, date)``; ``accounts`` holds the restored
    state of the accounts they name. A ledger line is listed whenever its account is not
    anonymised in the database, whatever its date: that is the case that closes the gate
    (``ledger_review``), and the operator must see every such line before it opens again.
    """
    grouped: dict[tuple[str, int], list[int]] = {}
    never: dict[tuple[str, int], tuple[list[int], str]] = {}
    role_events: dict[int, list[tuple[int, str | None]]] = {}
    for event_id, action, outcome, target_type, target_id, detail in events:
        if outcome != "success" or target_type != "user" or target_id is None:
            continue
        if action == "role_change":
            role_events.setdefault(target_id, []).append((event_id, detail))
        elif action in _REPLAYABLE_ACTIONS:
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

    for user_id, changes in role_events.items():
        items.append(_role_item(user_id, changes, accounts.get(user_id)))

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
    elif item.kind == DEMOTE and item.role in ROLE_DETAILS:
        # Only ever downwards, checked again on the locked row.
        if ROLE_RANK[item.role] < ROLE_RANK.get(user.role, 0):
            User.objects.filter(pk=user.pk).update(role=item.role)
            revoke_all(user)
            audit.record("role_change", OPERATOR, target, detail=[ROLE_DETAILS[item.role]])
    elif item.kind == MFA_RESET:
        reset_mfa(user, OPERATOR)
    elif item.kind == PW_RESET:
        # An expired temporary password: can_attempt() then uses the dummy hash, so the restored
        # (old) password is refused. ck_user_temp_expiry allows the value while the flag is set.
        User.objects.filter(pk=user.pk).update(
            must_change_password=True, temp_password_expires_at=timezone.now()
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
