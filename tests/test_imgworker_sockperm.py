"""D-03: the worker gives its socket the shared group and mode 0660 itself (ADR-015)."""

from __future__ import annotations

import pytest

from imgworker import sockperm


@pytest.mark.tc("TC-141")
def test_the_socket_gets_the_shared_group_and_mode_0660_without_a_new_owner() -> None:
    calls: list[tuple[str, object, object]] = []
    sockperm.share_socket(
        "/imgsock/imgworker.sock",
        10123,
        chown=lambda path, uid, gid: calls.append(("chown", path, (uid, gid))),
        chmod=lambda path, mode: calls.append(("chmod", path, mode)),
    )
    assert calls == [
        ("chown", "/imgsock/imgworker.sock", (-1, 10123)),
        ("chmod", "/imgsock/imgworker.sock", 0o660),
    ]


def test_a_refused_chown_is_raised_and_the_mode_is_not_widened() -> None:
    modes: list[int] = []

    def refuse(path: str, uid: int, gid: int) -> None:
        raise PermissionError(1, "Operation not permitted")

    with pytest.raises(PermissionError):
        sockperm.share_socket("/x", 10123, chown=refuse, chmod=lambda p, m: modes.append(m))
    assert modes == []


def test_the_group_is_10123_unless_the_environment_names_another() -> None:
    assert sockperm.socket_gid({}) == 10123
    assert sockperm.socket_gid({"IMGWORKER_SOCKET_GID": "10200"}) == 10200
    assert sockperm.SOCKET_MODE == 0o660
