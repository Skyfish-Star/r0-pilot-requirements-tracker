"""The compose stack on Docker: TC-197 and TC-202 (NFR-010, NFR-004, MOD-015, ADR-014).

These tests start the real stack, so they run only in the compose job of the CI workflow, on the
runner's Docker (CD-04, nothing is deployed anywhere else). Everywhere else they are skipped
(``conftest.py``: ``TRACKER_COMPOSE_TESTS=1`` switches them on). The job builds the three images
first (tags ``tracker-app``, ``tracker-imgworker`` and ``tracker-backup`` with the release tag in
``TRACKER_RELEASE``), makes throw-away secret files in ``TRACKER_SECRETS_DIR`` and a backup folder
in ``TRACKER_BACKUP_DIR``, and sets ``TRACKER_PUBLIC_HOST``. Every value is generated for the run;
the stack and its volumes are removed at the end of the module.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

pytestmark = pytest.mark.compose

ROOT = Path(__file__).resolve().parent.parent
HEALTHY = ("db", "app", "imgworker", "proxy", "maintenance", "backup")

# Runs inside the app container (``manage.py shell``): the app account, as the real app uses it.
SEED = """
import json, uuid
from django.db import transaction
from accounts.models import User
from attachments import files
from attachments.models import Attachment
from items import service

admin = User.objects.get(login_name="admin")
if not User.objects.filter(login_name="ci-reporter").exists():
    User.objects.create(
        login_name="ci-reporter", display_name="CI Reporter", role="Reporter",
        password="!no-login-ci",
    )
made = []
for number in range(3):
    with transaction.atomic():
        made.append(service.capture(admin, {
            "type": "requirement", "title": f"CI item {number}", "description": "generated",
            "priority": "Medium",
        }))
token = uuid.uuid4()
path = files.final_path(token, 1)
path.parent.mkdir(exist_ok=True)
path.write_bytes(b"\\x89PNG\\r\\n\\x1a\\n generated")
Attachment.objects.create(
    item=made[0], uuid=token, format_code=1, size_bytes=path.stat().st_size, uploaded_by=admin,
)
"""

COUNT = """
import json
from pathlib import Path
from django.conf import settings
from accounts.models import User
from attachments.models import Attachment
from items.models import Item

root = Path(settings.TRACKER_ATTACHMENT_ROOT)
print("COUNTS " + json.dumps({
    "accounts": User.objects.count(),
    "items": Item.objects.count(),
    "attachment_rows": Attachment.objects.count(),
    "attachment_files": len([p for p in root.glob("*/*") if p.parent.name != "incoming"]),
}))
"""


def compose(*args: str, stdin: str | None = None, check: bool = True, timeout: int = 600):
    result = subprocess.run(  # noqa: S603
        ["docker", "compose", *args],  # noqa: S607
        cwd=ROOT,
        input=stdin,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if check and result.returncode != 0:
        logs = subprocess.run(  # noqa: S603
            ["docker", "compose", "logs", "--no-color", "--tail", "60"],  # noqa: S607
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        pytest.fail(
            f"docker compose {' '.join(args)} failed ({result.returncode}):\n"
            f"{result.stderr[-3000:]}\n--- logs ---\n{logs.stdout[-6000:]}"
        )
    return result


def health(service: str) -> str:
    container = compose("ps", "-q", service, check=False).stdout.strip()
    if not container:
        return "absent"
    inspected = subprocess.run(  # noqa: S603
        [  # noqa: S607
            "docker",
            "inspect",
            "--format",
            "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}",
            container,
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return inspected.stdout.strip()


def diagnostics(states: dict[str, str]) -> str:
    """What a person needs to see why a service is not healthy (no secret is ever logged)."""
    parts = [
        f"states: {states}",
        "--- docker compose ps -a ---",
        compose("ps", "-a", check=False).stdout,
    ]
    for name, state in states.items():
        if state == "healthy":
            continue
        container = compose("ps", "-q", name, check=False).stdout.strip()
        inspected = subprocess.run(  # noqa: S603
            ["docker", "inspect", "--format", "{{json .State.Health}}", container],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        logs = compose("logs", "--no-color", "--tail", "200", name, check=False)
        parts += [
            f"--- {name}: docker inspect .State.Health ---",
            inspected.stdout.strip() or inspected.stderr.strip() or "(no container)",
            f"--- {name}: docker compose logs --tail 200 ---",
            logs.stdout[-8000:] + logs.stderr[-2000:],
        ]
    return "\n".join(parts)


def wait_until_healthy(seconds: int = 300) -> None:
    deadline = time.monotonic() + seconds
    states: dict[str, str] = {}
    while time.monotonic() < deadline:
        states = {name: health(name) for name in HEALTHY}
        if all(state == "healthy" for state in states.values()):
            return
        time.sleep(5)
    pytest.fail(f"the stack is not healthy after {seconds} s\n{diagnostics(states)}")


@pytest.fixture(scope="module")
def stack() -> Iterator[None]:
    compose("down", "--volumes", "--remove-orphans", check=False)
    compose("up", "--detach", timeout=900)
    try:
        wait_until_healthy()
        yield
    finally:
        # The CI job sets TRACKER_COMPOSE_KEEP=1 so that its log step can still see the stack;
        # its own "Tear the stack down" step then removes everything.
        if os.environ.get("TRACKER_COMPOSE_KEEP") != "1":
            compose("down", "--volumes", "--remove-orphans", check=False)


def in_app(*command: str, stdin: str | None = None) -> str:
    return compose("exec", "-T", "app", *command, stdin=stdin).stdout


def counts() -> dict[str, int]:
    output = in_app("python", "manage.py", "shell", stdin=COUNT)
    line = next(line for line in output.splitlines() if line.startswith("COUNTS "))
    data: dict[str, int] = json.loads(line.removeprefix("COUNTS "))
    return data


@pytest.mark.tc("TC-202")
def test_healthz_answers_200_ok_and_the_proxy_health_route_answers_204(stack: None) -> None:
    probe = (
        "import http.client as h, sys\n"
        "host, port, path, name = sys.argv[1:5]\n"
        "c = h.HTTPConnection(host, int(port), timeout=10)\n"
        "c.request('GET', path, headers={'Host': name})\n"
        "r = c.getresponse()\n"
        "print(r.status, r.read().decode().strip())\n"
    )
    # /healthz: the container health check of the app, inside the container (API-001).
    app_answer = in_app("python", "-c", probe, "127.0.0.1", "8000", "/healthz", "127.0.0.1").strip()
    assert app_answer == "200 ok"
    # /_proxy_health: the constant route of the proxy, reached from the app over the edge network.
    proxy_answer = in_app(
        "python", "-c", probe, "proxy", "8080", "/_proxy_health", "127.0.0.1"
    ).strip()
    assert proxy_answer == "204"
    # Both are what Docker's own health checks see.
    assert health("app") == "healthy"
    assert health("proxy") == "healthy"


@pytest.mark.tc("TC-197")
def test_the_data_survives_docker_compose_down_and_up_from_the_same_file(stack: None) -> None:
    compose("exec", "-T", "app", "python", "manage.py", "create_first_admin", check=True)
    in_app("python", "manage.py", "shell", stdin=SEED)
    before = counts()
    assert before["accounts"] >= 2
    assert before["items"] >= 3
    assert before["attachment_rows"] >= 1
    assert before["attachment_files"] >= 1

    compose("down", "--remove-orphans")  # no --volumes: named volumes survive (NFR-010)
    compose("up", "--detach", timeout=900)
    wait_until_healthy()

    assert counts() == before


def test_pillow_is_only_in_the_worker_image_and_the_worker_has_no_network(stack: None) -> None:
    app_has_pillow = compose(
        "exec", "-T", "app", "python", "-c", "import PIL", check=False
    ).returncode
    assert app_has_pillow != 0, "the app image must not contain Pillow (ADR-015)"
    worker_has_pillow = compose(
        "exec", "-T", "imgworker", "python", "-c", "import PIL; print(PIL.__version__)", check=False
    )
    assert worker_has_pillow.returncode == 0
    container = compose("ps", "-q", "imgworker").stdout.strip()
    network = subprocess.run(  # noqa: S603
        ["docker", "inspect", "--format", "{{.HostConfig.NetworkMode}}", container],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    ).stdout.strip()
    assert network == "none"


def test_only_the_proxy_publishes_ports_and_the_database_is_not_reachable_from_outside(
    stack: None,
) -> None:
    text = compose("ps", "--format", "json").stdout.strip()
    # Compose prints one JSON array (older versions) or one object per line (newer versions).
    rows = (
        json.loads(text)
        if text.startswith("[")
        else [json.loads(line) for line in text.splitlines() if line.strip()]
    )
    published = {
        row["Service"]: sorted(
            {p["PublishedPort"] for p in row.get("Publishers") or [] if p.get("PublishedPort")}
        )
        for row in rows
    }
    assert published["proxy"] == [8080, 8443]
    for name, ports in published.items():
        if name != "proxy":
            assert ports == [], name
