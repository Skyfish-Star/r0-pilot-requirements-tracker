"""Secrets from files (MOD-001, ADR-007).

A secret never appears in an environment variable value, in the image or in the repository.
The environment holds only the path of the file, in a variable whose name ends in ``_FILE``.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured


def read_secret(env_name: str, environ: Mapping[str, str] | None = None) -> str:
    """Return the content of the file named by ``environ[env_name]``.

    Only trailing line breaks are removed. A missing variable, an unreadable file or an empty
    file stops start-up with a message that names the variable and never the content.
    """
    env = os.environ if environ is None else environ
    path_text = env.get(env_name, "")
    if not path_text:
        raise ImproperlyConfigured(f"{env_name} is not set")
    try:
        value = Path(path_text).read_text(encoding="utf-8").rstrip("\r\n")
    except OSError as exc:
        raise ImproperlyConfigured(f"{env_name} names a file that cannot be read") from exc
    if not value:
        raise ImproperlyConfigured(f"{env_name} names an empty file")
    return value
