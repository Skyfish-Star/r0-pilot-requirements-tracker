"""Helpers of the stack tests (phase 5): docker compose, the seed, HTTPS clients, containers.

The stack is started by ``.github/scripts/start_stack.sh`` and seeded by ``seed_stack.sh`` (the
CI job ``stack``); these helpers only talk to it. Everything comes from the environment the
workflow sets: ``TRACKER_STACK_DIR`` (the CA root and the seed), ``TRACKER_PUBLIC_HOST``,
``TRACKER_RELEASE`` and the paths the compose file needs. No value here is a real credential.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

from stack_client import Client

ROOT = Path(__file__).resolve().parent.parent
OVERRIDE = ROOT / ".github" / "stack" / "compose.ci.yaml"
CLIENT_SOURCE = (Path(__file__).with_name("stack_client.py")).read_text("utf-8")
PROXY_ADDRESS = os.environ.get("TRACKER_PROXY_ADDRESS", "10.231.10.10")


def stack_dir() -> Path:
    return Path(os.environ["TRACKER_STACK_DIR"])


def public_host() -> str:
    return os.environ.get("TRACKER_PUBLIC_HOST", "tracker.localhost")


def release() -> str:
    return os.environ.get("TRACKER_RELEASE", "ci")


def run(
    command: list[str],
    *,
    input_text: str | None = None,
    check: bool = True,
    timeout: float = 300,
    binary: bool = False,
) -> subprocess.CompletedProcess[Any]:
    """Run a command. ``binary=True`` returns bytes: a search for a secret must read every byte,
    so it never decodes (an image, a dump or a log may hold bytes that are not UTF-8)."""
    result = subprocess.run(  # noqa: S603 - argument lists built by the tests, no shell
        command,
        input=input_text,
        capture_output=True,
        text=not binary,
        timeout=timeout,
        cwd=ROOT,
        check=False,
    )
    if check and result.returncode != 0:
        raise AssertionError(
            f"{' '.join(command[:6])} failed ({result.returncode}):\n"
            f"{result.stdout[-2000:]!r}\n{result.stderr[-3000:]!r}"
        )
    return result


def compose(*args: str, **kwargs: Any) -> subprocess.CompletedProcess[Any]:
    return run(
        ["docker", "compose", "--file", "compose.yaml", "--file", str(OVERRIDE), *args], **kwargs
    )


def in_app(script: str, *, service: str = "app") -> str:
    """Run Python in ``manage.py shell`` of a service, as its own database account."""
    return compose("exec", "-T", service, "python", "manage.py", "shell", input_text=script).stdout


ROOT_SQL = (
    'mariadb -uroot -p"$(cat /run/secrets/db_root_password)" --batch --skip-column-names -e "$0"'
)


def root_sql(sql: str) -> str:
    """Run SQL as root inside the db container (test set-up and reading only); tab separated."""
    return str(compose("exec", "-T", "db", "sh", "-c", ROOT_SQL, sql).stdout)


def root_sql_bytes(sql: str) -> bytes:
    """The same, as raw bytes (a table may hold binary columns)."""
    return bytes(compose("exec", "-T", "db", "sh", "-c", ROOT_SQL, sql, binary=True).stdout)


def seed() -> dict[str, Any]:
    path = stack_dir() / "seed.json"
    if not path.exists():
        raise AssertionError("the stack is not seeded: run .github/scripts/seed_stack.sh first")
    data: dict[str, Any] = json.loads(path.read_text("utf-8"))
    return data


def user(key: str) -> dict[str, Any]:
    found: dict[str, Any] = seed()["users"][key]
    return found


def client(**kwargs: Any) -> Client:
    """A client of the proxy over HTTPS. The internal CA of the CI stack is the trusted root."""
    host = public_host()
    options: dict[str, Any] = {
        "host": host,
        "port": 8443,
        "cafile": str(stack_dir() / "ca.pem"),
        "origin": f"https://{host}:8443",
    }
    options.update(kwargs)
    return Client(**options)


def logged_in(key: str) -> Client:
    account = user(key)
    visitor = client()
    answer = visitor.login(account["login"], account["password"])
    if answer.status != 302:
        raise AssertionError(f"the login of {key} answered {answer.status}")
    return visitor


def reset_limits() -> None:
    """Clear the failed-login rows, the address throttle and the account counters of the seeded
    accounts that a test counts on (never the locked one): the throttle is per client address and
    every test of this module comes from the same one."""
    names = (
        "', '".join(user(key)["login"] for key in ("adm", "tri", "rep", "rep2"))
        if (stack_dir() / "seed.json").exists()
        else ""
    )
    statements = [
        "DELETE FROM tracker_ops.login_throttle",
        "DELETE FROM tracker_ops.login_failure",
    ]
    if names:
        statements.append(
            "UPDATE tracker.user_account SET failed_login_count = 0, locked_until = NULL "  # noqa: S608
            f"WHERE login_name IN ('{names}')"
        )
    root_sql("; ".join(statements))


def container(service: str) -> str:
    found = compose("ps", "-a", "-q", service).stdout.strip()
    if not found:
        raise AssertionError(f"no container for {service}")
    return found.splitlines()[0]


def inspect(service: str) -> dict[str, Any]:
    out = run(["docker", "inspect", container(service)]).stdout
    data: dict[str, Any] = json.loads(out)[0]
    return data


SERVICES = ("volinit", "db", "migrate", "app", "imgworker", "proxy", "maintenance", "backup")


def run_python_in_app(driver: str) -> str:
    """Run the client source plus a driver inside the app container (a peer that is not the
    proxy, talking to the app on 127.0.0.1:8000); return its standard output."""
    script = CLIENT_SOURCE + "\n" + driver
    return compose("exec", "-T", "app", "python", "-", input_text=script).stdout


def run_python_on_edge(driver: str) -> str:
    """Run the client source plus a driver in a new container on the edge network: another
    client address for the proxy. The CA root is mounted read-only at /ca.pem."""
    script = CLIENT_SOURCE + "\n" + driver
    return run(
        [
            "docker",
            "run",
            "--rm",
            "-i",
            "--network",
            "tracker_edge",
            "--volume",
            f"{stack_dir() / 'ca.pem'}:/ca.pem:ro",
            "--entrypoint",
            "python",
            f"tracker-app:{release()}",
            "-",
        ],
        input_text=script,
    ).stdout
