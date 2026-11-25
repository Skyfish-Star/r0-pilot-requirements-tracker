"""INC-04 unit tests: the TOTP verifier and the temporary-password generator.

TC-213 and TC-214 are the planned cases; the other tests have no TC and check the pure helpers of
the code step (input normalisation, recovery-code shape, the QR code). None needs a database, so
they run locally and in CI. Every value is generated.
"""

from __future__ import annotations

import re

import pyotp
import pytest
from cryptography.fernet import Fernet, InvalidToken
from django.test import override_settings

from accounts import crypto, recovery, totp
from accounts.codes import is_totp_code, normalise_code
from accounts.passwords import (
    TEMP_PASSWORD_ALPHABET,
    TEMP_PASSWORD_LENGTH,
    generate_temp_password,
)

FROZEN_NOW = 1_700_000_010.0  # any fixed instant; the clock is an argument, not read


@pytest.mark.tc("TC-213", "TC-024")
def test_totp_window_is_plus_or_minus_one_step_and_each_code_works_once() -> None:
    secret = pyotp.random_base32()
    generator = pyotp.TOTP(secret)
    current = totp.step_at(FROZEN_NOW)
    last: int | None = None
    accepted: dict[int, bool] = {}
    for offset in (-2, -1, 0, 1, 2):
        code = generator.generate_otp(current + offset)
        first = totp.verify(secret, code, FROZEN_NOW, last)
        if first is not None:
            last = first
        second = totp.verify(secret, code, FROZEN_NOW, last)
        accepted[offset] = first is not None
        assert second is None, f"the second use of the step {offset} code was accepted"
        if first is not None:
            assert first == current + offset
    assert accepted == {-2: False, -1: True, 0: True, 1: True, 2: False}


@pytest.mark.tc("TC-214", "TC-036")
def test_generate_temp_password_gives_16_characters_from_62_and_no_repeats() -> None:
    assert len(TEMP_PASSWORD_ALPHABET) == 62 and len(set(TEMP_PASSWORD_ALPHABET)) == 62
    values = [generate_temp_password() for _ in range(10_000)]
    assert all(len(value) == 16 == TEMP_PASSWORD_LENGTH for value in values)
    assert all(set(value) <= set(TEMP_PASSWORD_ALPHABET) for value in values)
    assert len(set(values)) == 10_000


def test_an_older_step_than_the_last_accepted_one_is_a_replay() -> None:
    secret = pyotp.random_base32()
    current = totp.step_at(FROZEN_NOW)
    earlier = pyotp.TOTP(secret).generate_otp(current - 1)
    assert totp.verify(secret, earlier, FROZEN_NOW, current) is None
    assert totp.verify(secret, earlier, FROZEN_NOW, current - 2) == current - 1


def test_a_value_that_is_not_six_ascii_digits_is_never_a_totp_code() -> None:
    secret = pyotp.random_base32()
    code = pyotp.TOTP(secret).generate_otp(totp.step_at(FROZEN_NOW))
    for value in (code + "0", code[:5], " " + code, "٣" * 6, "abcdef", ""):
        assert totp.verify(secret, value, FROZEN_NOW, None) is None


@pytest.mark.parametrize(
    ("typed", "normal", "is_totp"),
    [
        ("123 456", "123456", True),
        ("123-456", "123456", True),
        (" 1 2-3 4-5 6 ", "123456", True),
        ("1234567", "1234567", False),
        ("12345", "12345", False),
        ("ABCD-EFGH-IJKL-MNOP", "abcdefghijklmnop", False),
        ("abcd efgh", "abcdefgh", False),
        ("٣٣٣٣٣٣", "٣٣٣٣٣٣", False),  # six non-ASCII digits are not a TOTP code
    ],
)
def test_the_code_field_is_normalised_and_routed_by_its_shape(
    typed: str, normal: str, is_totp: bool
) -> None:
    assert normalise_code(typed) == normal
    assert is_totp_code(normal) is is_totp


@pytest.mark.tc("TC-026")
def test_a_recovery_code_has_80_bits_in_groups_of_four() -> None:
    code = recovery.generate_code()
    assert len(code) == recovery.CODE_LENGTH == 16
    assert set(code) <= set(recovery.ALPHABET) and len(recovery.ALPHABET) == 32
    shown = recovery.display(code)
    assert re.fullmatch(r"[a-z2-7]{4}(-[a-z2-7]{4}){3}", shown)
    assert normalise_code(shown.upper()) == code
    assert not is_totp_code(code)  # a recovery code never takes the TOTP path


def test_the_recovery_hmac_depends_on_the_key_and_the_code() -> None:
    assert recovery.compute_hmac("k1", "abc") == recovery.compute_hmac("k1", "abc")
    assert recovery.compute_hmac("k1", "abc") != recovery.compute_hmac("k2", "abc")
    assert recovery.compute_hmac("k1", "abc") != recovery.compute_hmac("k1", "abd")
    assert len(recovery.compute_hmac("k1", "abc")) == 32


def test_no_more_than_two_recovery_keys_are_used() -> None:
    with override_settings(TRACKER_RECOVERY_KEYS=("a", "b", "c")):
        assert recovery.keys() == ["a", "b"]


def test_a_secret_encrypts_and_decrypts_with_any_configured_key() -> None:
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    with override_settings(TRACKER_ENCRYPTION_KEYS=(old,)):
        token = crypto.encrypt("JBSWY3DPEHPK3PXP")
    assert b"JBSWY3DPEHPK3PXP" not in token
    with override_settings(TRACKER_ENCRYPTION_KEYS=(new, old)):  # rotation: new first
        assert crypto.decrypt(token) == "JBSWY3DPEHPK3PXP"
    with override_settings(TRACKER_ENCRYPTION_KEYS=(new,)), pytest.raises(InvalidToken):
        crypto.decrypt(token)


def test_a_token_fits_the_varbinary_255_column() -> None:
    assert len(crypto.encrypt(totp.new_secret())) <= 255


def test_the_qr_svg_parts_hold_only_numbers_and_path_letters() -> None:
    secret = totp.new_secret()
    qr = totp.qr_svg(totp.provisioning_uri(secret, "someone"))
    assert re.fullmatch(r"(M\d+,\d+h\d+v1h-\d+z)+", qr.path)
    assert qr.size == qr.modules * totp.QR_SCALE
    assert qr.modules >= 21 + 2 * totp.QR_BORDER


def test_the_provisioning_uri_names_the_issuer_and_the_account() -> None:
    secret = totp.new_secret()
    uri = totp.provisioning_uri(secret, "anna.test")
    assert uri.startswith("otpauth://totp/")
    assert f"secret={secret}" in uri and "issuer=Requirements%20Tracker" in uri


def test_the_secret_is_shown_in_groups_of_four() -> None:
    assert totp.group("ABCDEFGHIJ") == "ABCD EFGH IJ"
