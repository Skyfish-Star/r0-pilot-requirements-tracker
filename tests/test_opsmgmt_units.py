"""INC-12 unit tests of the key rotation rule (API-037, SEC-052): no database, run locally.

``opsmgmt.rotation.reencrypt`` decides, for one stored token, whether it must be re-encrypted and
refuses a result that does not open under the primary key. They map to no TC; the command that
uses it is tested in ``test_operator_commands.py``. Every key and value is generated.
"""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet, InvalidToken

from opsmgmt.rotation import reencrypt


def key() -> str:
    return Fernet.generate_key().decode()


def test_a_token_under_the_previous_key_is_re_encrypted_under_the_new_primary_key() -> None:
    old, new = key(), key()
    token = Fernet(old).encrypt(b"SECRETVALUE")
    fresh = reencrypt(token, [new, old])
    assert fresh is not None and fresh != token
    assert Fernet(new).decrypt(fresh) == b"SECRETVALUE"
    with pytest.raises(InvalidToken):
        Fernet(old).decrypt(fresh)  # the old key alone no longer opens it


def test_a_token_that_already_uses_the_primary_key_is_left_alone() -> None:
    old, new = key(), key()
    token = Fernet(new).encrypt(b"SECRETVALUE")
    assert reencrypt(token, [new, old]) is None


def test_a_token_no_configured_key_opens_is_refused() -> None:
    token = Fernet(key()).encrypt(b"SECRETVALUE")
    with pytest.raises(InvalidToken):
        reencrypt(token, [key(), key()])


def test_garbage_is_refused() -> None:
    with pytest.raises(InvalidToken):
        reencrypt(b"not a fernet token", [key()])


def test_a_token_two_generations_old_still_opens_and_is_re_encrypted() -> None:
    old, new, third = key(), key(), key()
    token = Fernet(third).encrypt(b"SECRETVALUE")
    fresh = reencrypt(token, [new, old, third])  # two generations back still opens
    assert fresh is not None and Fernet(new).decrypt(fresh) == b"SECRETVALUE"
