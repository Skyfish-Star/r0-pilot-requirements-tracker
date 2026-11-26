"""The group and mode of the worker's socket (ADR-015, ADR-011, D-03).

The socket must belong to the shared group of the ``imgsock`` volume (10123), which the app is a
member of, and have mode 0660: no other user can connect. The directory's setgid bit would give
the group on its own, but ``volinit`` cannot set it (``chmod`` by a process without the FSETID
capability that is not in the file's group silently drops the bit), so the worker sets the group
itself after ``bind``. The worker is a member of the group (``group_add``), so ``chown`` to it is
allowed without a capability. Any failure is raised: a socket the app cannot reach must stop the
worker at start, not show up as an upload that answers 503.
"""

from __future__ import annotations

import os
from collections.abc import Callable

SOCKET_GID = 10123
SOCKET_MODE = 0o660


def socket_gid(env: dict[str, str] | None = None) -> int:
    """The group of the socket: ``IMGWORKER_SOCKET_GID`` or the design's 10123."""
    source = os.environ if env is None else env
    return int(source.get("IMGWORKER_SOCKET_GID", str(SOCKET_GID)))


def share_socket(
    path: str,
    gid: int,
    *,
    chown: Callable[[str, int, int], None] | None = None,
    chmod: Callable[[str, int], None] = os.chmod,
) -> None:
    """Give the socket at ``path`` the group ``gid`` (owner unchanged) and mode 0660."""
    change_group = chown if chown is not None else getattr(os, "chown")  # noqa: B009  # absent on Windows
    change_group(path, -1, gid)
    chmod(path, SOCKET_MODE)
