"""The schema-reset guard of ``conftest.py`` fails closed (extra test, maps to no TC)."""

from __future__ import annotations

import pytest

from dbguard import check_reset_allowed


def test_refuses_without_the_opt_in_on_a_local_host() -> None:
    with pytest.raises(RuntimeError, match="TRACKER_TEST_DB_RESET"):
        check_reset_allowed({})
    with pytest.raises(RuntimeError):
        check_reset_allowed({"TEST_DB_HOST": "localhost"})


def test_refuses_without_the_opt_in_on_a_remote_host_and_names_it() -> None:
    with pytest.raises(RuntimeError, match="db.example.invalid"):
        check_reset_allowed({"TEST_DB_HOST": "db.example.invalid"})


@pytest.mark.parametrize("value", ["", "0", "true", "yes", "2"])
def test_only_the_exact_value_one_opts_in(value: str) -> None:
    with pytest.raises(RuntimeError):
        check_reset_allowed({"TRACKER_TEST_DB_RESET": value})


def test_allows_with_the_opt_in() -> None:
    check_reset_allowed({"TRACKER_TEST_DB_RESET": "1"})
    check_reset_allowed({"TRACKER_TEST_DB_RESET": "1", "TEST_DB_HOST": "127.0.0.1"})
