"""INC-03 tests that need no database (map to no TC): hashing, slots, breach check, context.

They run locally and in CI. The Argon2id parameters are the production ones, so each hash or
verify takes a fraction of a second. Every value is generated; the breach service is a fake.
"""

from __future__ import annotations

import secrets
import threading
from pathlib import Path
from typing import Any

import pytest
from django.contrib.auth.hashers import Argon2PasswordHasher
from django.core.exceptions import ValidationError
from django.test import RequestFactory

from accounts.context import account_menu, notice
from accounts.models import AnonymousUser, User
from accounts.passwords import (
    DUMMY_HASH,
    BreachCheckUnavailable,
    BreachedPasswordValidator,
    check_length,
    hash_password,
    normalise,
    verify_password,
)
from accounts.slots import SlotsBusy, hash_slot
from accounts_support import FakeBreachService, sha1_upper
from policy.middleware import PUBLIC_VIEW_NAMES, is_declared, iter_views
from tracker import urls
from tracker.messages import TEXT, text_for

PREFIX = "argon2$argon2id$v=19$m=65536,t=3,p=1$"


@pytest.fixture
def slot_dir(settings: Any, tmp_path: Path) -> Path:
    settings.TRACKER_SLOT_DIR = str(tmp_path)
    return tmp_path


def test_hash_uses_argon2id_with_the_adr_002_parameters_and_a_fresh_salt() -> None:
    password = secrets.token_urlsafe(18)
    first, second = hash_password(password), hash_password(password)
    assert first.startswith(PREFIX)
    assert first != second
    assert password not in first


def test_verify_accepts_the_right_password_and_refuses_the_wrong_one() -> None:
    password = secrets.token_urlsafe(18)
    encoded = hash_password(password)
    assert verify_password(password, encoded) == (True, None)
    assert verify_password(password + "x", encoded) == (False, None)


def test_the_dummy_hash_has_the_same_cost_and_never_verifies() -> None:
    assert DUMMY_HASH.startswith(PREFIX)
    assert verify_password(secrets.token_urlsafe(18), None) == (False, None)
    assert verify_password("", DUMMY_HASH) == (False, None)


def test_a_hash_of_another_algorithm_never_verifies() -> None:
    legacy = "pbkdf2_sha256$1000$salt$" + "A" * 43 + "="
    assert verify_password("anything-at-all", legacy) == (False, None)
    assert verify_password("anything-at-all", "") == (False, None)


def test_a_hash_with_older_parameters_is_upgraded_after_a_right_password() -> None:
    password = secrets.token_urlsafe(18)
    stock = Argon2PasswordHasher()  # Django defaults: other memory, time and parallelism
    old = stock.encode(password, stock.salt())
    assert not old.startswith(PREFIX)
    ok, upgraded = verify_password(password, old)
    assert ok is True
    assert upgraded is not None and upgraded.startswith(PREFIX)
    assert verify_password("wrong-" + password, old) == (False, None)


def test_passwords_are_unicode_nfkc_normalised_before_hashing() -> None:
    assert normalise("ﬁx") == "fix"  # the "fi" ligature
    assert normalise("ＡＢＣ") == "ABC"  # full-width letters
    stored = "passｗord-value-1"  # a full-width w
    encoded = hash_password(stored)
    assert verify_password("password-value-1", encoded)[0] is True


@pytest.mark.parametrize(("length", "ok"), [(11, False), (12, True), (128, True), (129, False)])
def test_length_rule_is_12_to_128_characters(length: int, ok: bool) -> None:
    if ok:
        check_length("x" * length)
    else:
        with pytest.raises(ValidationError) as error:
            check_length("x" * length)
        assert error.value.code == "pw_length"


def test_two_slots_then_busy_then_free_again(slot_dir: Path) -> None:
    with hash_slot():
        with hash_slot(), pytest.raises(SlotsBusy), hash_slot():
            pytest.fail("a third slot must not exist")
        with hash_slot():  # the slot released by the inner block is free again
            pass
    with hash_slot():
        pass
    assert sorted(path.name for path in slot_dir.iterdir()) == [
        "tracker-hash-slot-0.lock",
        "tracker-hash-slot-1.lock",
    ]


def test_a_slot_is_released_when_the_block_fails(slot_dir: Path) -> None:
    with pytest.raises(RuntimeError), hash_slot():
        raise RuntimeError("the hash failed")
    with hash_slot(), hash_slot():
        pass


def test_a_busy_verify_raises_before_any_hashing(slot_dir: Path) -> None:
    results: list[object] = []

    def attempt() -> None:
        try:
            results.append(verify_password("x", None))
        except SlotsBusy:
            results.append("busy")

    with hash_slot(), hash_slot():
        worker = threading.Thread(target=attempt)
        worker.start()
        worker.join(timeout=10)
    assert results == ["busy"]


def test_breached_password_hit_miss_and_padding(breach: FakeBreachService) -> None:

    password = "Correct-" + secrets.token_hex(6)
    digest = sha1_upper(password)
    validator = BreachedPasswordValidator()

    breach.body = "0018A45C4D1DEF81644B54AB7F969B88D65:3\r\n"
    validator.validate(password)  # a miss passes
    breach.body += f"{digest[5:].lower()}:7\r\n"  # the suffix is compared ignoring case
    with pytest.raises(ValidationError) as error:
        validator.validate(password)
    assert error.value.code == "pw_breached"
    assert breach.requests[-1][1] == f"/range/{digest[:5]}"


@pytest.mark.parametrize(
    "failure", [TimeoutError("timed out"), ConnectionRefusedError("refused"), OSError("tls")]
)
def test_breach_check_fails_closed_when_the_service_cannot_be_reached(
    failure: BaseException, breach: FakeBreachService
) -> None:
    breach.error = failure
    with pytest.raises(BreachCheckUnavailable):
        BreachedPasswordValidator().validate("Some-valid-password-1")


def test_tests_cannot_reach_the_real_breach_service() -> None:
    with pytest.raises(AssertionError, match="real breached-password service"):
        BreachedPasswordValidator().validate("Some-valid-password-1")


def test_account_menu_is_empty_for_anonymous_and_logout_only_in_a_forced_state() -> None:
    request = RequestFactory().get("/")
    request.user = AnonymousUser()  # type: ignore[attr-defined]
    assert account_menu(request) == {}
    forced = User(
        login_name="f1", display_name="Forced", role="Reporter", must_change_password=True
    )
    forced.pk = 5
    request.user = forced  # type: ignore[attr-defined]
    menu = account_menu(request)["account"]
    assert menu["forced"] is True
    assert menu["logout_url"] == "/logout"
    assert "change_password_url" not in menu and "end_others_url" not in menu
    normal = User(
        login_name="n1", display_name="Normal", role="Reporter", must_change_password=False
    )
    normal.pk = 6
    request.user = normal  # type: ignore[attr-defined]
    menu = account_menu(request)["account"]
    assert menu["forced"] is False
    assert menu["end_others_url"] == "/account/sessions/end-others"


def test_notice_text_comes_only_from_the_allowlist() -> None:
    factory = RequestFactory()
    assert notice(factory.get("/?notice=others_ended")) == {"notice_text": TEXT["msg.others_ended"]}
    assert notice(factory.get("/?notice=pw_changed"))["notice_text"] == TEXT["msg.pw_changed"]
    assert notice(factory.get("/?notice=<script>"))["notice_text"] is None
    assert notice(factory.get("/"))["notice_text"] is None
    assert text_for(None) is None and text_for("msg.unknown") is None


def test_the_fixed_password_check_text_is_unchanged() -> None:
    assert TEXT["msg.pw_check_down"] == "The password check is unavailable, try again later"


def test_every_routed_view_is_declared_or_public() -> None:
    names = {name for name, _ in iter_views(urls.urlpatterns)}
    assert {"login", "logout", "change_own_password", "end_other_sessions"} <= names
    for name, view in iter_views(urls.urlpatterns):
        assert is_declared(view) or name in PUBLIC_VIEW_NAMES, name


def test_the_user_model_has_no_last_login_and_no_permission_mixin() -> None:
    fields = {field.name for field in User._meta.get_fields()}
    assert "last_login" not in fields
    assert "password" in fields
    assert not hasattr(User, "user_permissions") and not hasattr(User, "has_perm")
    assert User._meta.db_table == "user_account"


# --- SR-008: the temporary password is claimed with a compare-and-set (no database) -------------


class _FakeManager:
    """Stands in for ``User.objects``: records each filter and update, answers a set row count."""

    def __init__(self, rows: int) -> None:
        self.rows = rows
        self.calls: list[tuple[dict[str, Any], dict[str, Any]]] = []

    def filter(self, **guard: Any) -> Any:
        manager = self

        class _Query:
            def __init__(self, conditions: dict[str, Any]) -> None:
                self.conditions = conditions

            def filter(self, **more: Any) -> Any:  # chained filters add their conditions
                return _Query({**self.conditions, **more})

            def update(self, **values: Any) -> int:
                manager.calls.append((self.conditions, values))
                return manager.rows

        return _Query(guard)


def _fake_user(**fields: Any) -> Any:
    from types import SimpleNamespace

    base = {
        "pk": 7,
        "must_change_password": True,
        "temp_password_expires_at": None,
        "has_totp": False,
        "failed_login_count": 0,
        "locked_until": None,
    }
    return SimpleNamespace(**{**base, **fields})


def _backend_with(monkeypatch: pytest.MonkeyPatch, rows: int) -> tuple[Any, _FakeManager]:
    from types import SimpleNamespace

    from accounts import backend

    manager = _FakeManager(rows)
    monkeypatch.setattr(backend, "User", SimpleNamespace(objects=manager))
    return backend.TrackerBackend, manager


def test_the_claim_guards_on_the_flag_and_the_expiry_that_were_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime

    expires = datetime(2026, 11, 26, 8, 0, 0, tzinfo=UTC)
    backend_class, manager = _backend_with(monkeypatch, 1)
    assert backend_class.claim_temporary_password(_fake_user(temp_password_expires_at=expires))
    assert backend_class.claim_temporary_password(_fake_user())  # the value read was NULL
    (first_guard, first_values), (second_guard, _) = manager.calls
    assert first_guard == {
        "pk": 7,
        "must_change_password": True,
        "temp_password_expires_at": expires,
    }
    assert set(first_values) == {"temp_password_expires_at"}
    assert second_guard == {
        "pk": 7,
        "must_change_password": True,
        "temp_password_expires_at__isnull": True,
    }


def test_a_claim_that_changes_no_row_is_refused_and_nothing_else_is_written(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend_class, manager = _backend_with(monkeypatch, 0)
    user = _fake_user(failed_login_count=2)
    assert backend_class._succeeded(user, "upgraded-hash") is False
    assert len(manager.calls) == 1  # only the claim: no hash upgrade, no counter reset


def test_a_login_without_a_temporary_password_makes_no_claim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend_class, manager = _backend_with(monkeypatch, 1)
    user = _fake_user(must_change_password=False, failed_login_count=2)
    assert backend_class._succeeded(user, "upgraded-hash") is True
    assert len(manager.calls) == 1
    guard, values = manager.calls[0]
    assert guard == {"pk": 7}
    assert values == {"password": "upgraded-hash", "failed_login_count": 0, "locked_until": None}
