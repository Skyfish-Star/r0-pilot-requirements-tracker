"""Small helpers shared by the Admin user views (MOD-005)."""

from __future__ import annotations

import re
from typing import Final

from django.http import HttpRequest, HttpResponse, HttpResponseNotAllowed

from accounts.models import User

LIST_PATH: Final = "/manage/users/"
UPDATED_REDIRECT: Final = f"{LIST_PATH}?notice=user_updated"

# The form and confirm tokens are 22 URL-safe characters; only a value of that alphabet is echoed
# back into a re-rendered page.
_TOKEN_SHAPE: Final = re.compile(r"[A-Za-z0-9_-]{1,64}")


def wrong_method(request: HttpRequest, allowed: list[str]) -> HttpResponse | None:
    """405 with ``Allow`` for any other method."""
    return None if request.method in allowed else HttpResponseNotAllowed(allowed)


def echo_token(value: object) -> str:
    """The token to put back into a re-rendered form: the submitted one if it has the alphabet."""
    return value if isinstance(value, str) and _TOKEN_SHAPE.fullmatch(value) else ""


def find_target(user_id: int) -> User | None:
    """The account named in the URL, or None (the caller answers 404 after the policy check)."""
    target: User | None = User.objects.filter(pk=user_id).first()
    return target
