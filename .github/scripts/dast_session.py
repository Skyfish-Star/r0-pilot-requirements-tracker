"""Signs a seeded DAST account in through the real login and prints its session cookie.

    python .github/scripts/dast_session.py dast_user|dast_admin
    DAST_SESSION=__Host-sessionid=... python .github/scripts/dast_session.py --check dast_user


Used by dast_stack.sh (phase 5, VD-05). The account comes from seed_stack.py. The Reporter has no
second step; the Admin has TOTP, and its code is computed from the seeded secret. The only output
is ``__Host-sessionid=<value>`` on stdout, which the caller keeps in a variable, masks and never
prints. Before it prints, the script checks that the cookie really opens a page of the role.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pyotp

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
import stack_support as stack  # noqa: E402

COOKIE = "__Host-sessionid"
PAGES = {"dast_user": "/items/", "dast_admin": "/manage/users/"}


def main(key: str) -> str:
    if key not in PAGES:
        raise SystemExit(f"unknown DAST account {key!r}")
    account = stack.user(key)
    stack.reset_limits()  # the e2e run before this one may have left failures on the address
    visitor = stack.client()
    answer = visitor.login(account["login"], account["password"])
    if account["totp"]:
        if answer.status != 302 or not (answer.header("Location") or "").endswith("/login/code"):
            raise SystemExit(f"the password step of {key} answered {answer.status}")
        token = visitor.csrf_token("/login/code")
        answer = visitor.request(
            "POST",
            "/login/code",
            form={
                "code": pyotp.TOTP(account["totp"]).now(),
                "next": "",
                "csrfmiddlewaretoken": token,
            },
        )
    if answer.status != 302:
        raise SystemExit(f"the login of {key} answered {answer.status}")
    page = visitor.request("GET", PAGES[key])
    if page.status != 200:
        raise SystemExit(f"the session of {key} got {page.status} on {PAGES[key]}")
    value = visitor.cookies.get(COOKIE)
    if not value:
        raise SystemExit(f"the login of {key} set no {COOKIE} cookie")
    return f"{COOKIE}={value}"


def check(key: str) -> int:
    """Open the role's page with the cookie in ``DAST_SESSION`` (ST-001): 0 while it is still a
    live session, 1 when it is not. Prints the status only, never the cookie."""
    if key not in PAGES:
        raise SystemExit(f"unknown DAST account {key!r}")
    name, _, value = os.environ.get("DAST_SESSION", "").partition("=")
    if name != COOKIE or not value:
        raise SystemExit("DAST_SESSION must hold __Host-sessionid=<value>")
    visitor = stack.client()
    visitor.cookies[COOKIE] = value
    page = visitor.request("GET", PAGES[key])
    print(f"session check of {key}: GET {PAGES[key]} answered {page.status}")
    return 0 if page.status == 200 else 1


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--check":
        sys.exit(check(sys.argv[2]))
    if len(sys.argv) != 2:
        raise SystemExit(
            "usage: dast_session.py dast_user|dast_admin | --check dast_user|dast_admin"
        )
    print(main(sys.argv[1]))
