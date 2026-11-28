"""Phase 5 security tests against the running compose stack (batch 5).

TC-013, TC-015, TC-061 (the fresh-stack part), TC-067, TC-086, TC-092, TC-135 (the proxy cut),
TC-141 (the OOM decode in the real worker container, ADR-015), TC-143, TC-154, TC-155, TC-156,
TC-186, TC-187, TC-188, TC-190, TC-236 and TC-287 to TC-290.

The CI job ``stack`` builds nothing: it loads the images of the ``images`` job, starts the real
compose stack with the CI copy of the Caddyfile (Caddy's own CA instead of Let's Encrypt, VD-02;
everything else is the production proxy configuration) and seeds users through ``manage.py`` in
the app container. These tests then talk to the proxy over HTTPS, trusting the root of that CA,
and to the containers with ``docker inspect`` and ``docker compose exec``. They run only where
``TRACKER_STACK_TESTS=1`` and the stack is up; they cannot run on the development PC.

Test order matters in one place: the fresh-stack test (TC-061) runs before the seed. The workflow
runs it alone first (``-k fresh_stack``), seeds, then runs the rest (``-k "not fresh_stack"``).
Every client comes from one address, so the address throttle is cleared (as root, in the db
container, test data only) before each test that logs in. Every value is generated.
"""

from __future__ import annotations

import html
import ipaddress
import json
import os
import re
import shutil
import statistics
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

import stack_support as stack
from audit.codes import ADDRESS_ACTIONS
from tracker.messages import TEXT
from tracker.middleware import CONTENT_SECURITY_POLICY

pytestmark = pytest.mark.stack

SANDBOX = "default-src 'none'; sandbox"
EDGE_ADDRESS = stack.PROXY_ADDRESS
LOGIN_FAILED = TEXT["msg.login_failed"]
SECRET_FILES = (
    "django_secret_key",
    "app_encryption_key",
    "recovery_code_key",
    "db_app_password",
    "db_migrate_password",
    "db_audit_retention_password",
    "db_maint_password",
    "db_backup_password",
    "db_root_password",
)


@pytest.fixture(autouse=True)
def clean_limits() -> None:
    stack.reset_limits()


def fixed_headers(response: Any, csp: str = CONTENT_SECURITY_POLICY) -> None:
    """The three headers of TC-086, each exactly once and exactly as fixed."""
    assert response.all("X-Content-Type-Options") == ["nosniff"]
    assert response.all("Referrer-Policy") == ["same-origin"]
    assert response.all("Content-Security-Policy") == [csp]


SECRET_ENV = re.compile(r"(?i)password|secret|token|_key")
# The one variable of the images' environment that matches and is not a secret: the python base
# image sets GPG_KEY to the 40-hex fingerprint of the public key that signs the Python source
# release (it verifies the tarball at image build time). A public fingerprint is not a credential.
# The exclusion holds only while the value is such a fingerprint, so a real key put in a variable
# of that name would still be found.
PUBLIC_BASE_IMAGE_ENV = {"GPG_KEY": re.compile(r"[0-9A-F]{40}")}


def secret_like_env(environment: list[str]) -> list[str]:
    """The names of the environment entries that look like a secret, minus the public one."""
    found = []
    for entry in environment:
        if not SECRET_ENV.search(entry):
            continue
        name, _, value = entry.partition("=")
        public = PUBLIC_BASE_IMAGE_ENV.get(name)
        if public is not None and public.fullmatch(value):
            continue
        found.append(name)
    return found


def upload_diagnostics() -> str:
    """What a person needs to see why the app could not use the worker (no secret is printed)."""
    parts = []
    for label, command in (
        ("worker log", ["logs", "--no-color", "--tail", "60", "imgworker"]),
        ("app log", ["logs", "--no-color", "--tail", "40", "app"]),
        (
            "/imgsock in the app",
            ["exec", "-T", "app", "ls", "-lnd", "/imgsock", "/imgsock/imgworker.sock"],
        ),
        (
            "/imgsock in the worker",
            ["exec", "-T", "imgworker", "ls", "-lnd", "/imgsock", "/imgsock/imgworker.sock"],
        ),
        ("id in the app", ["exec", "-T", "app", "id"]),
    ):
        done = stack.compose(*command, check=False)
        parts.append(f"--- {label} ---\n{str(done.stdout)[-1500:]}{str(done.stderr)[-500:]}")
    probe = (
        "import socket\ns = socket.socket(socket.AF_UNIX)\ns.settimeout(3)\n"
        "try:\n    s.connect('/imgsock/imgworker.sock')\n    print('connect ok')\n"
        "except OSError as error:\n    print('connect failed', repr(error))\n"
    )
    done = stack.compose("exec", "-T", "app", "python", "-c", probe, check=False)
    parts.append(f"--- connect from the app ---\n{done.stdout}{done.stderr}")
    return "\n".join(parts)


def failed(response: Any) -> bool:
    return bool(
        response.status == 200 and html.unescape(LOGIN_FAILED) in html.unescape(response.text)
    )


def secret_value(name: str) -> str:
    return stack.run(["sudo", "cat", f"{os.environ['TRACKER_SECRETS_DIR']}/{name}"]).stdout.strip()


# --- TC-061, before the seed ---------------------------------------------------------------------


@pytest.mark.tc("TC-061")
def test_default_logins_are_refused_on_a_fresh_stack() -> None:
    """No first-Admin command has run and nothing is seeded: the database holds no account, the
    built image holds no seeded account or default credential, and the three usual guesses fail."""
    counted = stack.in_app(
        "from accounts.models import User\nprint('ACCOUNTS', User.objects.count())\n"
    )
    assert "ACCOUNTS 0" in counted, counted

    # The same scan as the static test (tests/credential_scan.py, with its two named exclusions),
    # run inside the built image over the application tree and the deploy scripts.
    source = (Path(__file__).with_name("credential_scan.py")).read_text("utf-8")
    driver = (
        "\n"
        "import json\n"
        "from pathlib import Path\n"
        "import accounts\n"
        "found = []\n"
        "roots = [Path(accounts.__file__).resolve().parent.parent, Path('/deploy')]\n"
        "for root in roots:\n"
        "    for path in sorted(root.rglob('*')) if root.exists() else []:\n"
        "        if path.suffix not in {'.py', '.sh', '.json', '.sql', '.yaml'}:\n"
        "            continue\n"
        "        if not path.is_file() or path.stat().st_size > 1_000_000:\n"
        "            continue\n"
        "        if 'site-packages' in path.parts:\n"
        "            continue\n"
        "        found += problems(path.as_posix(), path.read_text('utf-8', 'replace'))\n"
        "print('HITS', json.dumps(sorted(set(found))))\n"
    )
    out = stack.run(
        [
            "docker",
            "run",
            "--rm",
            "-i",
            "--entrypoint",
            "python",
            f"tracker-app:{stack.release()}",
            "-",
        ],
        input_text=source + driver,
    ).stdout
    assert "HITS []" in out, out

    for name, password in (("admin", "admin"), ("admin", "password"), ("admin", "")):
        answer = stack.client().login(name, password)
        assert failed(answer), (name, password, answer.status)


# --- TC-067 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-067")
def test_the_session_cookie_attributes_over_https() -> None:
    account = stack.user("rep")
    visitor = stack.client()
    answer = visitor.login(account["login"], account["password"])
    assert answer.status == 302
    cookies = [c for c in answer.all("Set-Cookie") if c.startswith("__Host-sessionid=")]
    assert len(cookies) == 1, answer.all("Set-Cookie")
    attributes = [part.strip().lower() for part in cookies[0].split(";")[1:]]
    assert "secure" in attributes and "httponly" in attributes
    assert "samesite=lax" in attributes and "path=/" in attributes
    assert not any(part.startswith("domain") for part in attributes)


# --- TC-086 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-086")
def test_every_response_carries_the_fixed_security_headers() -> None:
    rep, tri = stack.logged_in("rep"), stack.logged_in("tri")
    item, attachment = stack.seed()["items"][0], stack.seed()["attachment"]
    responses: dict[str, tuple[Any, int, str]] = {}

    def add(label: str, response: Any, status: int, csp: str = CONTENT_SECURITY_POLICY) -> None:
        responses[label] = (response, status, csp)

    add("page", rep.request("GET", "/items/"), 200)
    add("redirect", stack.client().request("GET", "/items/"), 302)
    add("400", rep.request("GET", "/?status=Done"), 400)
    add("403", rep.request("GET", "/manage/users/"), 403)
    add("404", rep.request("GET", "/items/999999/"), 404)
    token = tri.csrf_token(f"/items/{item}/")
    add(
        "409",
        tri.request(
            "POST",
            f"/items/{item}/status",
            form={"to": "In progress", "version": "999", "csrfmiddlewaretoken": token},
        ),
        409,
    )
    base = f"/items/{attachment['item']}/attachments/{attachment['id']}"
    # Both attachment routes carry the sandbox policy of the design (API-019, API-020).
    add("attachment download", rep.request("GET", f"{base}/download"), 200, SANDBOX)
    add("attachment inline", rep.request("GET", f"{base}/inline"), 200, SANDBOX)
    visitor = stack.client()
    for number in range(10):  # ten failed logins from this address, then the 11th is 429
        visitor.login(f"nobody-{number}", "wrong-" + stack.user("rep")["password"])
    add("429", visitor.login(stack.user("rep")["login"], stack.user("rep")["password"]), 429)
    stack.reset_limits()
    stack.root_sql(
        "UPDATE tracker_ops.ops_state SET value = 'pending' WHERE name = 'restore_state'; "
        "UPDATE tracker_ops.ops_state SET value = 'manual' WHERE name = 'restore_reason'"
    )
    try:
        add("503", stack.client().request("GET", "/login"), 503)
    finally:
        stack.root_sql(
            "UPDATE tracker_ops.ops_state SET value = 'clear' WHERE name = 'restore_state'; "
            "UPDATE tracker_ops.ops_state SET value = 'none' WHERE name = 'restore_reason'"
        )
    # There is no way to make the real app answer 500 on demand; the 500 page is covered by the
    # app tests (tests/test_errors_and_headers.py, tests/test_security_access.py::TC-090).
    for label, (response, status, csp) in responses.items():
        assert response.status == status, (label, response.status)
        fixed_headers(response, csp)


# --- TC-092 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-092")
def test_an_unknown_host_is_refused_by_the_app_and_the_proxy() -> None:
    direct = stack.run_python_in_app(
        "c = Client(scheme='http', host='127.0.0.1', port=8000, host_header='evil.example',\n"
        "           extra_headers={'X-Forwarded-Proto': 'https'})\n"
        "r = c.request('GET', '/login')\n"
        "print('DIRECT', r.status)\n"
    )
    assert "DIRECT 400" in direct, direct  # the app answers 400 before any handler
    through = stack.client(host_header="evil.example").request("GET", "/login")
    assert through.status != 200 and "Log in" not in through.text
    plain = stack.client(scheme="http", port=8080, host_header="evil.example").request("GET", "/")
    assert plain.status == 404 and "Not Found" in plain.text
    fixed_headers(plain)


# --- TC-141 (in the real worker container) -----------------------------------------------------


@pytest.mark.tc("TC-141")
def test_a_25_megapixel_png_decodes_inside_the_worker_memory_limit() -> None:
    """ADR-015: the largest allowed image (25,000,000 pixels, 4 bytes each) is decoded by the real
    worker container under its own memory limit and the worker survives it."""
    import io

    from PIL import Image

    tri = stack.logged_in("tri")
    item = stack.seed()["items"][1]
    path = f"/items/{item}/attachments"

    def png(size: tuple[int, int], mode: str) -> bytes:
        output = io.BytesIO()
        Image.new(mode, size).save(output, format="PNG")
        return output.getvalue()

    token = tri.csrf_token(f"/items/{item}/")
    big = tri.upload(path, "big.png", png((5000, 5000), "RGBA"), "image/png", token=token)
    if big.status != 302:
        pytest.fail(
            f"the 25 MP upload answered {big.status}\n{big.text[-600:]}\n{upload_diagnostics()}"
        )
    worker = stack.inspect("imgworker")
    assert worker["State"]["OOMKilled"] is False
    assert worker["State"]["Running"] is True
    too_big = tri.upload(path, "over.png", png((25_000_001, 1), "1"), "image/png", token=token)
    assert too_big.status == 400 and html.unescape(TEXT["msg.upload_type"]) in html.unescape(
        too_big.text
    )
    health = stack.compose(
        "exec", "-T", "imgworker", "python", "-m", "imgworker", "ping", check=False
    )
    assert health.returncode == 0  # the worker keeps answering
    assert stack.inspect("imgworker")["State"]["OOMKilled"] is False


# --- TC-143 and TC-186: the containers ---------------------------------------------------------


@pytest.mark.tc("TC-143")
def test_the_worker_container_is_sealed() -> None:
    info = stack.inspect("imgworker")
    assert info["HostConfig"]["NetworkMode"] == "none"
    assert set(info["NetworkSettings"]["Networks"]) == {"none"}
    assert info["HostConfig"]["CapDrop"] == ["ALL"] and info["HostConfig"]["ReadonlyRootfs"] is True
    mounts = {mount["Destination"] for mount in info["Mounts"]}
    assert mounts == {"/imgsock"}, mounts  # the socket volume only: no secret, no data
    assert secret_like_env(info["Config"]["Env"]) == []


@pytest.mark.tc("TC-186")
def test_no_container_runs_as_root_or_privileged() -> None:
    for service in stack.SERVICES:
        info = stack.inspect(service)
        host = info["HostConfig"]
        assert host["Privileged"] is False, service
        assert host["CapDrop"] == ["ALL"] and host["ReadonlyRootfs"] is True, service
        assert not [m for m in info["Mounts"] if "docker.sock" in m["Source"]], service
        if service == "volinit":  # the one-shot job that sets the owner of the volumes
            # Docker reports capabilities with the CAP_ prefix.
            assert sorted(c.removeprefix("CAP_") for c in host["CapAdd"]) == ["CHOWN", "FOWNER"]
            continue
        assert info["Config"]["User"].split(":")[0] not in {"", "0", "root"}, service
        assert not host["CapAdd"], service
        if service != "migrate":  # the one-shot job has ended; the others are running
            uid = stack.compose("exec", "-T", service, "id", "-u").stdout.strip()
            assert uid.isdigit() and int(uid) != 0, (service, uid)


# --- TC-187 ------------------------------------------------------------------------------------

CONNECT = (
    "import socket\ns = socket.socket()\ns.settimeout(5)\n"
    "try:\n    s.connect(('1.1.1.1', 443))\n    print('CONNECTED')\n"
    "except OSError as error:\n    print('BLOCKED', type(error).__name__)\n"
)


@pytest.mark.tc("TC-187")
def test_only_the_app_and_the_proxy_have_a_route_out() -> None:
    results = {
        "db": stack.compose(
            "exec",
            "-T",
            "db",
            "bash",
            "-c",
            "timeout 5 bash -c 'exec 3<>/dev/tcp/1.1.1.1/443' && echo CONNECTED || echo BLOCKED",
            check=False,
        ).stdout,
        "backup": stack.compose(
            "exec", "-T", "backup", "python3", "-c", CONNECT, check=False
        ).stdout,
        "maintenance": stack.compose(
            "exec", "-T", "maintenance", "python", "-c", CONNECT, check=False
        ).stdout,
        "imgworker": stack.compose(
            "exec", "-T", "imgworker", "python", "-c", CONNECT, check=False
        ).stdout,
        "migrate": stack.compose(
            "run",
            "--rm",
            "--no-deps",
            "--entrypoint",
            "python",
            "migrate",
            "-c",
            CONNECT,
            check=False,
        ).stdout,
    }
    for service, output in results.items():
        assert "BLOCKED" in output and "CONNECTED" not in output, (service, output)
    out = stack.compose("exec", "-T", "app", "python", "-c", CONNECT, check=False).stdout
    assert "CONNECTED" in out, out  # the control: the app has its route out


# --- TC-236 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-236")
def test_the_migrate_secret_and_the_tls_key_volume_are_mounted_only_where_adr_007_says() -> None:
    """ADR-007 mounts db_migrate_password in ``migrate`` and ``db`` (the db init creates the
    migrate account); the TLS volume belongs to ``proxy``, and ``volinit`` only sets its owner."""
    migrate_secret = secret_value("db_migrate_password")
    secrets_of: dict[str, list[str]] = {}
    volumes_of: dict[str, set[str]] = {}
    for service in stack.SERVICES:
        info = stack.inspect(service)
        secrets_of[service] = sorted(
            m["Destination"] for m in info["Mounts"] if m["Destination"].startswith("/run/secrets/")
        )
        volumes_of[service] = {m.get("Name", "") for m in info["Mounts"]}
        assert not [e for e in info["Config"]["Env"] if migrate_secret in e], service
    holders = {
        s for s, mounts in secrets_of.items() if "/run/secrets/db_migrate_password" in mounts
    }
    assert holders == {"migrate", "db"}
    assert {s for s, names in volumes_of.items() if "tracker_caddy_data" in names} == {
        "proxy",
        "volinit",
    }
    assert secrets_of["proxy"] == []
    proxy_env = stack.inspect("proxy")["Config"]["Env"]
    assert secret_like_env(proxy_env) == []


# --- TC-155, TC-156 and TC-190: the database accounts ------------------------------------------

PROBE = """
import json
from django.db import DatabaseError, connection

def attempt(sql):
    try:
        with connection.cursor() as cursor:
            cursor.execute(sql)
    except DatabaseError as error:
        return error.args[0] if error.args else "error"
    return "allowed"

results = {name: attempt(sql) for name, sql in {
    "update_audit": "UPDATE tracker_audit.audit_log SET outcome = 'success' WHERE id < 0",
    "delete_audit": "DELETE FROM tracker_audit.audit_log WHERE id < 0",
    "drop_table": "DROP TABLE IF EXISTS tracker.stack_probe_table",
    "create_user": "CREATE USER 'stack_probe'@'%' IDENTIFIED BY 'generated-probe-value'",
}.items()}
print("PROBE " + json.dumps(results))
"""
DENIED = {1044, 1142, 1227, 1370}


def probe_results(output: str) -> dict[str, Any]:
    line = next(line for line in output.splitlines() if line.startswith("PROBE "))
    results: dict[str, Any] = json.loads(line.removeprefix("PROBE "))
    return results


@pytest.mark.tc("TC-155", "TC-190")
def test_the_app_account_cannot_change_or_delete_audit_rows() -> None:
    results = probe_results(stack.in_app(PROBE))
    assert set(results) == {"update_audit", "delete_audit", "drop_table", "create_user"}
    for name, outcome in results.items():
        assert outcome in DENIED, (name, outcome)
    for key in ("rep", "tri"):
        assert stack.logged_in(key).request("GET", "/manage/audit").status == 403


@pytest.mark.tc("TC-156")
def test_the_audit_retention_account_deletes_an_old_entry_and_the_app_account_cannot() -> None:
    insert = (
        "from django.db import connection\n"
        "with connection.cursor() as cursor:\n"
        '    cursor.execute("INSERT INTO tracker_audit.audit_log (occurred_at, actor_type, action, '
        "outcome) VALUES (NOW(6) - INTERVAL 400 DAY, 'system', 'restore_detected', 'success')\")\n"
        '    cursor.execute("INSERT INTO tracker_audit.audit_log (occurred_at, actor_type, action, '
        "outcome) VALUES (NOW(6), 'system', 'restore_detected', 'success')\")\n"
    )
    stack.in_app(insert)
    old = (
        "SELECT COUNT(*) FROM tracker_audit.audit_log WHERE occurred_at < NOW(6) - INTERVAL 365 DAY"
    )
    assert int(stack.root_sql(old).strip()) >= 1
    refused = probe_results(stack.in_app(PROBE))
    assert refused["delete_audit"] in DENIED  # the app account cannot delete audit rows
    stack.compose("exec", "-T", "maintenance", "python", "manage.py", "prune_audit")
    assert int(stack.root_sql(old).strip()) == 0  # audit_retention deleted the old one
    recent = "SELECT COUNT(*) FROM tracker_audit.audit_log WHERE action = 'restore_detected'"
    assert int(stack.root_sql(recent).strip()) >= 1  # and kept the new one


# --- TC-188 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-188")
def test_no_secret_is_in_an_image_the_dump_or_a_backup_set(tmp_path: Path) -> None:
    values = [secret_value(name) for name in SECRET_FILES]
    assert all(len(value) >= 16 for value in values)
    patterns = tmp_path / "stackpat"
    patterns.write_text("\n".join(values) + "\n", encoding="utf-8")
    patterns.chmod(0o644)
    for image in ("tracker-app", "tracker-imgworker", "tracker-backup"):
        found = stack.run(
            [
                "docker",
                "run",
                "--rm",
                "--entrypoint",
                "sh",
                "--volume",
                f"{patterns}:/stackpat:ro",
                f"{image}:{stack.release()}",
                "-c",
                "grep -rlaF -f /stackpat --exclude=stackpat --exclude-dir=proc --exclude-dir=sys "
                "--exclude-dir=dev / 2>/dev/null; true",
            ],
            binary=True,
        ).stdout.strip()
        assert found == b"", (image, found)
    dump = stack.compose(
        "exec",
        "-T",
        "db",
        "sh",
        "-c",
        'mariadb-dump -uroot -p"$(cat /run/secrets/db_root_password)" '
        "--databases tracker tracker_ops tracker_audit",
        timeout=300,
        binary=True,
    ).stdout
    assert len(dump) > 1000
    assert not [v for v in values if v.encode() in dump]  # raw bytes, nothing decoded
    backup = Path(os.environ["TRACKER_BACKUP_DIR"])
    deadline = time.monotonic() + 180
    while not stack.run(["sudo", "find", str(backup), "-type", "f"], binary=True).stdout.strip():
        assert time.monotonic() < deadline, "the backup job wrote no set"
        time.sleep(5)
    hits = stack.run(
        ["sudo", "grep", "-rlaF", "-f", str(patterns), str(backup)], check=False, binary=True
    ).stdout.strip()
    assert hits == b"", hits


# --- TC-154 ------------------------------------------------------------------------------------


def png_with_text(text: str) -> bytes:
    """A small valid PNG whose text chunk holds ``text`` in clear."""
    import io

    from PIL import Image, PngImagePlugin

    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", text)
    output = io.BytesIO()
    Image.new("RGB", (8, 8), (10, 20, 30)).save(output, format="PNG", pnginfo=info)
    return output.getvalue()


# The shell text that reads the active and the rolled (and gzipped) access log files; the DAST
# script uses the same file.
ACCESS_LOG_SCRIPT = (
    Path(__file__).resolve().parents[1] / ".github" / "scripts" / "proxy_access_log.sh"
)


def access_addresses(access: bytes) -> list[str]:
    """Every ``remote_ip`` and ``client_ip`` value of the JSON lines of the proxy's access log."""
    found: list[str] = []
    for line in access.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        request = entry.get("request") if isinstance(entry, dict) else None
        if isinstance(request, dict):
            found += [str(request[key]) for key in ("remote_ip", "client_ip") if key in request]
    return found


def is_masked(address: str) -> bool:
    """True for a network address cut to /24 (IPv4) or /48 (IPv6): the host bits are zero."""
    ip = ipaddress.ip_address(address)
    return int(ip) & (0xFF if ip.version == 4 else (1 << 80) - 1) == 0


@pytest.mark.tc("TC-154")
def test_no_secret_or_personal_value_is_in_any_log() -> None:
    mark = os.urandom(4).hex()
    rep_account, adm_account = stack.user("rep2"), stack.user("adm")
    rep = stack.client()
    assert rep.login(rep_account["login"], rep_account["password"]).status == 302
    session = rep.cookies["__Host-sessionid"]
    changed_to = f"Changed-{mark}-" + os.urandom(6).hex()
    rep.post_form(
        "/account/password",
        {
            "current_password": rep_account["password"],
            "new_password": changed_to,
            "new_password2": changed_to,
        },
        token_from="/account/password",
    )
    title, description = f"Title-{mark}", f"Description-{mark}"
    created = rep.post_form(
        "/items/new",
        {"title": title, "description": description, "type": "requirement", "priority": "Medium"},
        token_from="/items/new",
    )
    assert created.status == 302
    # The upload of the case (VA-006): a marker in the file name and another in the file content
    # (an uncompressed PNG text chunk, so the bytes of the request hold it in clear).
    # The redirect after the capture carries the confirmation notice (designed): the path is
    # asserted exactly and the query is exactly that notice.
    location = urlsplit(str(created.header("Location") or ""))
    item_path = location.path
    assert re.fullmatch(r"/items/\d+/", item_path), location.geturl()
    assert location.query == "notice=item_created", location.geturl()
    upload_name, upload_content = f"Upload-{mark}.png", f"Content-{mark}-" + os.urandom(6).hex()
    uploaded = rep.upload(
        f"{item_path}attachments",
        upload_name,
        png_with_text(upload_content),
        "image/png",
        token=rep.csrf_token(item_path),
    )
    assert uploaded.status == 302, (uploaded.status, uploaded.text[-300:])
    jane = f"Jane Doe {mark}"
    stack.client().login(jane, f"Wrong-{mark}-password")
    rep.request("GET", f"/items/?query-{mark}=QS{mark}")
    markers = [
        rep_account["password"],
        changed_to,
        session,
        title,
        description,
        jane,
        f"QS{mark}",
        f"query-{mark}",
        rep_account["display"],
        adm_account["totp"],
        upload_name,
        upload_content,
    ]
    logs = stack.compose("logs", "--no-color", timeout=300, binary=True).stdout
    access = stack.compose(
        "exec",
        "-T",
        "proxy",
        "sh",
        "-c",
        ACCESS_LOG_SCRIPT.read_text(encoding="utf-8"),
        check=False,
        binary=True,
    ).stdout
    audit_rows = stack.root_sql_bytes("SELECT * FROM tracker_audit.audit_log")
    everything = logs + access + audit_rows
    assert len(access) > 0 and len(audit_rows) > 0
    for value in markers:
        assert value.encode() not in everything, value[:12]  # raw bytes, nothing decoded
    # The access log holds no query string.
    assert not re.search(b'"uri":"[^"]*' + re.escape(b"?"), access)
    # Client addresses in the access log are masked: /24 for IPv4, /48 for IPv6 (SEC-071).
    logged = access_addresses(access)
    assert logged, "the access log holds no client address field to check"
    for address in logged:
        assert is_masked(address), address
    assert not re.search(rb"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.(?!0\b)\d{1,3}\b", access)
    actions = ",".join(f"'{action}'" for action in sorted(ADDRESS_ACTIONS))
    stray = stack.root_sql(
        "SELECT COUNT(*) FROM tracker_audit.audit_log WHERE actor_address IS NOT NULL "  # noqa: S608
        f"AND action NOT IN ({actions})"
    )
    assert int(stray.strip()) == 0  # addresses only in failed-login entries


# --- TC-287 to TC-290, TC-135: what the proxy answers itself -----------------------------------


@pytest.mark.tc("TC-287", "TC-135")
def test_an_11_mb_upload_is_cut_by_the_proxy_with_the_fixed_headers() -> None:
    tri = stack.logged_in("tri")
    item = stack.seed()["items"][2]
    answer = tri.request(
        "POST",
        f"/items/{item}/attachments",
        body=os.urandom(11_000_000),
        headers={"Content-Type": "application/octet-stream"},
    )
    assert answer.status == 413
    fixed_headers(answer)


class UploadCase:
    """A new item of the Triager, its upload path and the means to count what an upload stored."""

    def __init__(self) -> None:
        import io

        from PIL import Image

        self.tri = stack.logged_in("tri")
        created = self.tri.post_form(
            "/items/new",
            {
                "title": f"Upload-{os.urandom(3).hex()}",
                "description": "Generated description",
                "type": "requirement",
                "priority": "Medium",
            },
            token_from="/items/new",
        )
        assert created.status == 302
        self.item_path = urlsplit(str(created.header("Location") or "")).path
        assert re.fullmatch(r"/items/\d+/", self.item_path), self.item_path
        self.item_id = self.item_path.strip("/").split("/")[-1]
        self.attach = f"{self.item_path}attachments"
        small = io.BytesIO()
        Image.new("RGB", (16, 16), (10, 20, 30)).save(small, format="PNG")
        self.valid = small.getvalue()
        self.rows_before, self.files_before = self.rows(), attachment_files()

    def rows(self) -> int:
        count = stack.root_sql(
            f"SELECT COUNT(*) FROM tracker.attachment WHERE item_id = {self.item_id}"  # noqa: S608
        )
        return int(count.strip())

    def padded(self, size: int) -> bytes:
        """A valid PNG followed by zero bytes up to exactly ``size`` bytes."""
        return self.valid + bytes(size - len(self.valid))

    def stored_nothing(self) -> bool:
        return self.rows() == self.rows_before and attachment_files() == self.files_before


@pytest.mark.tc("TC-135")
def test_a_chunked_upload_without_a_content_length_is_411_at_any_size() -> None:
    """ST-008, THR-017, TC-135 "with and without a Content-Length header", VD-28, D-30. The body
    goes through the proxy as ``Transfer-Encoding: chunked`` in 64 KiB blocks with no
    Content-Length. Caddy 2.11.9 forwards such a body without a Content-Length even when it fits
    its buffer and streams one that does not, so the proxy refuses every one of them, at any size,
    with 411 and the body "411 Length Required", the fixed headers and HSTS, before the app is
    contacted. Nothing is stored: the row and file counts do not change."""
    case = UploadCase()
    token = case.tri.csrf_token(case.item_path)
    answers = {
        "11 MB": case.tri.request(
            "POST",
            case.attach,
            body=os.urandom(11_000_000),
            headers={"Content-Type": "application/octet-stream"},
            chunked=True,
        ),
        "10,000,001 bytes": case.tri.upload(
            case.attach,
            "over.png",
            case.padded(10_000_001),
            "image/png",
            token=token,
            chunked=True,
        ),
        "10,000,000 bytes": case.tri.upload(
            case.attach,
            "exact.png",
            case.padded(10_000_000),
            "image/png",
            token=token,
            chunked=True,
        ),
    }
    for label, answer in answers.items():
        assert answer.status == 411, (label, answer.status, answer.text[-300:])
        assert answer.text.strip() == "411 Length Required", (label, answer.text[-300:])
        fixed_headers(answer)
        assert hsts_max_age(answer) >= 31_536_000, label
        assert case.stored_nothing(), label


@pytest.mark.tc("TC-135")
def test_the_upload_size_limits_with_a_content_length_through_the_proxy() -> None:
    """TC-135 with a Content-Length header (VD-28 keeps these limits): an 11 MB body is cut by the
    proxy (413, fixed headers, HSTS; also ``test_an_11_mb_upload_is_cut_by_the_proxy_with_the_
    fixed_headers`` and ``test_hsts_is_on_the_proxys_own_413_and_404_answers``); a valid PNG padded
    to 10,000,001 bytes, which fits the proxy's 10.5 MB, gets the app's 413 ``msg.upload_size``
    and nothing is stored; one of exactly 10,000,000 bytes is accepted (302), one row and one
    file."""
    case = UploadCase()
    cut = case.tri.request(
        "POST",
        case.attach,
        body=os.urandom(11_000_000),
        headers={"Content-Type": "application/octet-stream"},
    )
    assert cut.status == 413, (cut.status, cut.text[-300:])
    fixed_headers(cut)
    assert hsts_max_age(cut) >= 31_536_000
    assert case.stored_nothing()

    token = case.tri.csrf_token(case.item_path)
    over = case.tri.upload(
        case.attach, "over.png", case.padded(10_000_001), "image/png", token=token
    )
    assert over.status == 413, (over.status, over.text[-300:])
    assert html.unescape(TEXT["msg.upload_size"]) in html.unescape(over.text)
    fixed_headers(over)
    assert case.stored_nothing()

    token = case.tri.csrf_token(case.item_path)
    exact = case.tri.upload(
        case.attach, "exact.png", case.padded(10_000_000), "image/png", token=token
    )
    assert exact.status == 302, (exact.status, exact.text[-300:], upload_diagnostics())
    assert case.rows() == case.rows_before + 1
    assert len(attachment_files() - case.files_before) == 1


@pytest.mark.tc("TC-288")
def test_healthz_through_the_proxy_is_404_with_the_fixed_headers() -> None:
    answer = stack.client().request("GET", "/healthz")
    assert answer.status == 404
    fixed_headers(answer)


@pytest.mark.tc("TC-289")
def test_plain_http_is_redirected_with_the_fixed_headers() -> None:
    answer = stack.client(scheme="http", port=8080).request("GET", "/")
    assert 300 <= answer.status < 400
    assert (answer.header("Location") or "").startswith("https://")
    fixed_headers(answer)


@pytest.mark.tc("TC-290")
def test_the_proxy_adds_exactly_one_of_each_security_header() -> None:
    rep = stack.logged_in("rep")
    attachment = stack.seed()["attachment"]
    inline = rep.request(
        "GET", f"/items/{attachment['item']}/attachments/{attachment['id']}/inline"
    )
    listing = rep.request("GET", "/items/")
    assert inline.status == 200 and listing.status == 200
    fixed_headers(inline, SANDBOX)
    fixed_headers(listing)
    assert len(inline.all("Strict-Transport-Security")) == 1
    assert len(listing.all("Strict-Transport-Security")) == 1


# --- TC-015 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-015")
def test_login_timing_of_the_four_account_states_differs_by_at_most_50_ms() -> None:
    """Interleaved samples of the four account states, medians compared (VA-004, ST-005). The
    address throttle limits one address to 10 failures in 5 minutes, so the test sends 2 per state
    per round (8 failures) and clears the throttle between rounds (as root, test data only): 100
    rounds give the 200 samples per state that the case asks for. The bound is the 50 ms of the
    case, on medians. Every sample opens a new TLS connection and all four states do the same work
    (one Argon2id verification, SEC-075), interleaved, so runner noise hits them alike. On a
    failure the message holds the four medians, to decide whether the runner or the code differs."""
    rounds, per_round = 100, 2
    rep, dis, lock = stack.user("rep"), stack.user("dis"), stack.user("lock")
    cases = {
        "existing": (rep["login"], "wrong-" + rep["password"]),
        "unknown": (f"nobody-{os.urandom(3).hex()}", "wrong-" + rep["password"]),
        "locked": (lock["login"], lock["password"]),
        "disabled": (dis["login"], dis["password"]),
    }
    visitors = {name: stack.client() for name in cases}
    tokens = {name: visitors[name].csrf_token("/login") for name in cases}
    samples: dict[str, list[float]] = {name: [] for name in cases}
    for _ in range(rounds):
        stack.reset_limits()
        for _ in range(per_round):
            for name, (login_name, password) in cases.items():
                started = time.perf_counter()
                answer = visitors[name].request(
                    "POST",
                    "/login",
                    form={
                        "login_name": login_name,
                        "password": password,
                        "csrfmiddlewaretoken": tokens[name],
                    },
                )
                samples[name].append(time.perf_counter() - started)
                assert failed(answer), (name, answer.status)
    assert {name: len(values) for name, values in samples.items()} == dict.fromkeys(cases, 200)
    medians = {name: statistics.median(values) for name, values in samples.items()}
    assert max(medians.values()) - min(medians.values()) <= 0.050, medians


# --- TC-013 ------------------------------------------------------------------------------------

AUDIT_ADDRESSES = (
    "import ipaddress, json\n"
    "from audit.models import AuditLog\n"
    "rows = AuditLog.objects.filter(action='login_failure').order_by('id')\n"
    "print('ADDRESSES ' + json.dumps([str(ipaddress.ip_address(bytes(r.actor_address))) "
    "for r in rows]))\n"
)


def audit_addresses() -> list[str]:
    output = stack.in_app(AUDIT_ADDRESSES)
    line = next(line for line in output.splitlines() if line.startswith("ADDRESSES "))
    found: list[str] = json.loads(line.removeprefix("ADDRESSES "))
    return found


@pytest.mark.tc("TC-013")
def test_a_forged_forwarded_header_is_ignored_through_the_proxy() -> None:
    rep = stack.user("rep")
    forged = "203.0.113.9"
    base = len(audit_addresses())  # failures of earlier tests stay in the audit log
    # 1. Ten failed logins straight at the app (the peer is not the proxy) with a forged header.
    direct = stack.run_python_in_app(
        f"c = Client(scheme='http', host='127.0.0.1', port=8000,\n"
        f"           host_header='{stack.public_host()}',\n"
        f"           origin='https://{stack.public_host()}',\n"
        "           extra_headers={'X-Forwarded-Proto': 'https',\n"
        f"                          'X-Forwarded-For': '{forged}'}})\n"
        "print('DIRECT', [c.login(f'nobody-{n}', 'wrong-value').status for n in range(10)])\n"
    )
    assert "DIRECT [200, 200, 200, 200, 200, 200, 200, 200, 200, 200]" in direct, direct
    first = audit_addresses()[base:]
    assert first == ["127.0.0.1"] * 10, first  # the connection address, never the forged one

    # 2. Ten failed logins through the proxy as client X, then the 11th is throttled.
    visitor = stack.client()
    for number in range(10):
        visitor.login(f"nobody-{number}", "wrong-value")
    assert visitor.login(rep["login"], rep["password"]).status == 429
    proxied = audit_addresses()[base + 10 :]
    assert len(proxied) == 10 and len(set(proxied)) == 1
    x_address = proxied[0]
    assert x_address not in {forged, "127.0.0.1", EDGE_ADDRESS}

    # 3. Client Y, another container on the edge network, is not throttled and logs in.
    other = stack.run_python_on_edge(
        f"c = Client(host='{stack.public_host()}', port=8443, connect_to='{EDGE_ADDRESS}',\n"
        "           cafile='/ca.pem',\n"
        f"           origin='https://{stack.public_host()}:8443')\n"
        f"r = c.login({rep['login']!r}, {rep['password']!r})\n"
        "print('Y', r.status, r.header('Location'))\n"
    )
    assert "Y 302 /" in other, other
    assert audit_addresses()[base + 10 :] == proxied  # Y's login added no failure and X's stay X's

    # 4. The real attack (ST-003, THR-035): client X sends its own X-Forwarded-For through the
    # proxy, a different one on every request, one of them the address of a victim, to dodge the
    # address throttle or to put another address in the audit log. The proxy overwrites the header
    # with the connection address, so X is still throttled on the 11th attempt and every audit
    # address is X's.
    stack.reset_limits()
    seen = len(audit_addresses())
    victim = "198.51.100.200"
    spoofed = [victim, "192.0.2.10", victim, "192.0.2.11", "192.0.2.12"]
    spoofed += [f"192.0.2.{20 + number}" for number in range(5)]
    for number, claimed in enumerate(spoofed):
        liar = stack.client(extra_headers={"X-Forwarded-For": claimed})
        assert failed(liar.login(f"nobody-{number}", "wrong-value")), claimed
    liar = stack.client(extra_headers={"X-Forwarded-For": "192.0.2.99"})
    assert liar.login(rep["login"], rep["password"]).status == 429  # the 11th, a new "address"
    forged_failures = audit_addresses()[seen:]
    assert forged_failures == [x_address] * 10, forged_failures
    assert not set(forged_failures) & {*spoofed, "192.0.2.99", victim}
    assert audit_addresses()[base + 10 : base + 10 + 10] == proxied  # X's earlier entries unchanged

    # 5. Two header-smuggling variants that Caddy's header_up does not replace (ST-010, THR-035):
    # the header name with underscores (X_Forwarded_For is another header to Caddy; gunicorn must
    # not map it to HTTP_X_FORWARDED_FOR, header_map "drop") and two X-Forwarded-For lines. Five
    # failed logins of each kind from client X, then the 11th attempt is throttled, and every
    # audit address is X's real address and none of the claimed ones.
    stack.reset_limits()
    seen = len(audit_addresses())
    claimed_values = [f"192.0.2.{150 + number}" for number in range(10)]
    for number, claimed in enumerate(claimed_values):
        if number < 5:
            headers: dict[str, str | list[str]] = {"X_Forwarded_For": claimed}
        else:
            headers = {"X-Forwarded-For": [claimed, victim]}
        sneaky = stack.client(extra_headers=headers)
        assert failed(sneaky.login(f"nobody-{number}", "wrong-value")), claimed
    sneaky = stack.client(extra_headers={"X_Forwarded_For": "192.0.2.199"})
    assert sneaky.login(rep["login"], rep["password"]).status == 429  # the 11th attempt
    smuggled = audit_addresses()[seen:]
    assert smuggled == [x_address] * 10, smuggled
    assert not set(smuggled) & {*claimed_values, victim, "192.0.2.199"}


# --- TC-179 (VA-002): restore_verify with the real minisign and age -----------------------------

RESTORE_VERIFY = Path(__file__).resolve().parent.parent / "src" / "deploy" / "restore_verify.py"


def verify_tool(
    arguments: list[str], *, store: Path, out: Path, keys: Path, writable_store: bool = False
) -> Any:
    """Run ``restore_verify.py`` inside the backup image, whose minisign and age are the ones the
    job signs and encrypts with. The set is a copy on the runner; nothing is mounted writable
    except the output folder (and the copy itself, when a test signs a file in it)."""
    mode = "rw" if writable_store else "ro"
    command = [
        "docker",
        "run",
        "--rm",
        "--network",
        "none",
        "--user",
        f"{os.getuid()}:{os.getgid()}",
        "--entrypoint",
        "python3",
        "--volume",
        f"{RESTORE_VERIFY}:/rv/restore_verify.py:ro",
        "--volume",
        f"{store}:/store:{mode}",
        "--volume",
        f"{keys}:/keys:ro",
        "--volume",
        f"{out}:/out:rw",
        f"tracker-backup:{stack.release()}",
        "/rv/restore_verify.py",
        *arguments,
    ]
    return stack.run(command, check=False, timeout=600)


def manifests_of(store: Path) -> list[dict[str, Any]]:
    found = [json.loads(path.read_text("utf-8")) for path in store.glob("manifest-*.json")]
    return sorted(found, key=lambda manifest: int(manifest["sequence"]))


def file_of(manifest: dict[str, Any], role: str) -> str:
    return str(next(entry["name"] for entry in manifest["files"] if role == entry["role"]))


def run_backup_on_demand() -> Any:
    """Run one backup night in the backup container as it runs at night; retry while the lock of a
    run in progress (the catch-up backup of the start) is taken. Returns the finished process."""
    for _ in range(24):
        done = stack.compose(
            "exec",
            "-T",
            "backup",
            "python3",
            "/deploy/backup_job.py",
            "run",
            "--on-demand",
            check=False,
        )
        if done.returncode == 0:
            return done
        assert "another run is active" in done.stderr, (done.stdout, done.stderr[-600:])
        time.sleep(5)
    pytest.fail("the on-demand backup could not start: the lock stayed taken")


def attachment_files() -> set[str]:
    """Every stored attachment file (``aa/<uuid>.<ext>``) of the volume, listed by the app."""
    listing = stack.compose(
        "exec",
        "-T",
        "app",
        "find",
        "/data/attachments",
        "-type",
        "f",
        "-printf",
        "%P\n",
    ).stdout
    return {line for line in str(listing).splitlines() if line}


def upload_one_attachment() -> str:
    """Upload a valid PNG through the proxy as the Triager; return the stored path relative to the
    volume (the one file that is new)."""
    before = attachment_files()
    tri = stack.logged_in("tri")
    item = stack.seed()["items"][2]
    token = tri.csrf_token(f"/items/{item}/")
    sent = tri.upload(
        f"/items/{item}/attachments",
        f"Perm-{os.urandom(4).hex()}.png",
        png_with_text("volume-permission-case"),
        "image/png",
        token=token,
    )
    assert sent.status == 302, (sent.status, sent.text[-300:])
    new = attachment_files() - before
    assert len(new) == 1, new
    return next(iter(new))


def stat_in(service: str, path: str) -> str:
    """``stat -c '%u:%g %a'`` of a path, inside a service container."""
    done = stack.compose("exec", "-T", service, "stat", "-c", "%u:%g %a", path)
    return str(done.stdout).strip()


@pytest.mark.tc("TC-138")
def test_the_attachment_volume_keeps_group_10120_and_setgid_so_the_backup_can_read_an_upload(
    tmp_path: Path,
) -> None:
    """D-21 (SEC-054, ADR-011): the volume root and ``incoming`` are 10001:10120 with mode 2770
    once the stack is up; a shard directory made by an upload is 10001:10120 2770 and the stored
    file has group 10120 and mode 640; the backup service (10003, read-only mount) lists and
    reads it; a backup run exits 0 and the manifest of that night lists the file in its catalog."""
    assert stat_in("app", "/data/attachments") == "10001:10120 2770"
    assert stat_in("app", "/data/attachments/incoming") == "10001:10120 2770"

    stored = upload_one_attachment()
    shard, name = stored.split("/", 1)
    assert re.fullmatch(r"[0-9a-f]{2}", shard), stored
    assert stat_in("app", f"/data/attachments/{shard}") == "10001:10120 2770"
    assert stat_in("app", f"/data/attachments/{stored}") == "10001:10120 640"

    # The backup service, as 10003 with its read-only mount, lists the shard and reads the file.
    reader = (
        "import os; "
        f"listed = {name!r} in os.listdir('/data/attachments/{shard}'); "
        f"size = len(open('/data/attachments/{stored}', 'rb').read()); "
        "print(os.getuid(), listed, size)"
    )
    seen = stack.compose("exec", "-T", "backup", "python3", "-c", reader).stdout.split()
    assert seen[:2] == ["10003", "True"] and int(seen[2]) > 0, seen

    done = run_backup_on_demand()
    assert done.returncode == 0, done.stderr
    copy = tmp_path / "set"
    copy.mkdir()
    backup = Path(os.environ["TRACKER_BACKUP_DIR"])
    stack.run(["sudo", "cp", "-a", f"{backup}/.", str(copy)])
    stack.run(["sudo", "chown", "-R", f"{os.getuid()}:{os.getgid()}", str(copy)])
    last = manifests_of(copy)[-1]
    catalog = json.loads((copy / file_of(last, "catalog")).read_text("utf-8"))
    assert stored in catalog["files"], sorted(catalog["files"])[:5]
    assert int(last["counts"]["attachment_files"]) == len(catalog["files"])


@pytest.mark.tc("TC-179")
def test_restore_verify_with_the_real_tools_passes_a_good_set_and_refuses_the_bad_ones(
    tmp_path: Path,
) -> None:
    """The unit tests of restore_verify use a fake signature check (G4 left this to phase 5).
    Here the set is written by the real backup job (real age, real minisign, the real key of the
    stack), and ``restore_verify`` runs with the real minisign and age on the good set and on
    each bad variant: an unsigned file, one flipped byte, an altered manifest (the signature
    check), an out-of-sequence set, an incomplete set, a file signed by another key, a signature
    taken from another file and a wrong offline fingerprint. A refused restore starts no sink."""
    backup = Path(os.environ["TRACKER_BACKUP_DIR"])
    keys = stack.stack_dir() / "keys"
    # An explicit upload through the proxy, so that the backup of this test always has a stored
    # attachment to read and cannot pass on the seed alone (D-21).
    upload_one_attachment()
    deadline = time.monotonic() + 240
    while not stack.run(
        ["sudo", "find", str(backup), "-name", "manifest-*.json"], binary=True
    ).stdout.strip():
        assert time.monotonic() < deadline, "the catch-up backup wrote no manifest"
        time.sleep(5)
    # A second night, so that the chain has two manifests (an increment).
    run_backup_on_demand()

    good = tmp_path / "good"
    good.mkdir()
    stack.run(["sudo", "cp", "-a", f"{backup}/.", str(good)])
    stack.run(["sudo", "chown", "-R", f"{os.getuid()}:{os.getgid()}", str(good)])
    chain = manifests_of(good)
    assert len(chain) >= 2 and chain[-1]["kind"] == "incremental", [m["label"] for m in chain]
    base, last = chain[0], chain[-1]
    label = str(last["label"])
    db_name, att_base = file_of(last, "db"), f"att-{base['label']}-full.tar.age"

    fingerprint = verify_tool(
        ["fingerprint", "--public-key", "/keys/backup.pub"],
        store=good,
        out=tmp_path,
        keys=keys,
    )
    assert fingerprint.returncode == 0, fingerprint.stderr
    offline = str(fingerprint.stdout).strip()
    assert re.fullmatch(r"[0-9a-f]{64}", offline), offline

    def attempt(
        name: str, store: Path, *, command: str = "restore", expected: str = offline
    ) -> Any:
        out = tmp_path / f"out-{name}"
        out.mkdir()
        arguments = [
            command,
            "--store",
            "/store",
            "--label",
            label,
            "--public-key",
            "/keys/backup.pub",
            "--expected-fingerprint",
            expected,
            "--record-out",
            "/out/record.json",
        ]
        if command == "restore":
            arguments += [
                "--age-identity",
                "/keys/identity.txt",
                "--db-sink",
                "dd of=/out/db.sql status=none",
                "--att-sink",
                "dd of=/out/att.bin status=none oflag=append conv=notrunc",
            ]
        done = verify_tool(arguments, store=store, out=out, keys=keys)
        record_file = out / "record.json"
        record = json.loads(record_file.read_text("utf-8")) if record_file.exists() else {}
        return done, record, out

    # The good set: verified, then restored through the real age into two stand-in sinks.
    done, record, _ = attempt("verify", good, command="verify")
    assert done.returncode == 0, done.stderr
    assert record["result"] == "verified" and record["public_key_fingerprint"]["match"] is True
    assert [m["label"] for m in record["manifests"]] == [m["label"] for m in chain]
    done, record, out = attempt("good", good)
    assert done.returncode == 0, done.stderr
    assert record["result"] == "restored"
    plain = (out / "db.sql").read_bytes()
    assert b"CREATE TABLE" in plain, plain[:200]  # the real age decrypted the real dump
    assert (out / "att.bin").stat().st_size > 0

    def variant(name: str) -> Path:
        target = tmp_path / f"set-{name}"
        shutil.copytree(good, target)
        return target

    unsigned = variant("unsigned")
    (unsigned / f"{db_name}.minisig").unlink()
    flipped = variant("flipped")
    data = bytearray((flipped / db_name).read_bytes())
    data[len(data) // 2] ^= 0x01
    (flipped / db_name).write_bytes(bytes(data))
    altered = variant("altered")
    manifest_file = altered / f"manifest-{label}.json"
    changed = json.loads(manifest_file.read_text("utf-8"))
    changed["counts"]["attachment_files"] = int(changed["counts"]["attachment_files"]) + 1
    manifest_file.write_text(json.dumps(changed, indent=2, sort_keys=True) + "\n", "utf-8")
    skipped = variant("out-of-sequence")
    (skipped / f"manifest-{base['label']}.json").unlink()
    incomplete = variant("incomplete")
    (incomplete / att_base).unlink()
    swapped = variant("swapped-signature")
    shutil.copyfile(swapped / f"{att_base}.minisig", swapped / f"{db_name}.minisig")
    foreign = variant("other-key")
    other = tmp_path / "other-key"
    other.mkdir()
    for arguments in (
        ["-G", "-W", "-p", "/k/other.pub", "-s", "/k/other.key"],
        ["-S", "-s", "/k/other.key", "-m", f"/store/{db_name}", "-x", f"/store/{db_name}.minisig"],
    ):
        if arguments[0] == "-S":
            (foreign / f"{db_name}.minisig").unlink()
        stack.run(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "--user",
                f"{os.getuid()}:{os.getgid()}",
                "--entrypoint",
                "minisign",
                "--volume",
                f"{foreign}:/store:rw",
                "--volume",
                f"{other}:/k:rw",
                f"tracker-backup:{stack.release()}",
                *arguments,
            ]
        )

    refused = {
        "unsigned": (unsigned, "not signed", offline),
        "flipped": (flipped, "does not match its manifest", offline),
        "altered": (altered, "signature of manifest", offline),
        "out-of-sequence": (skipped, "out of sequence", offline),
        "incomplete": (incomplete, "incomplete set", offline),
        "swapped-signature": (swapped, "signature of", offline),
        "other-key": (foreign, "signature of", offline),
        "wrong-fingerprint": (good, "fingerprint", "00" * 32),
    }
    for name, (store, reason, expected) in refused.items():
        done, record, out = attempt(name, store, expected=expected)
        assert done.returncode == 1, (name, done.returncode, done.stderr)
        assert record.get("result") == "refused" and reason in str(record.get("refusal")), (
            name,
            record.get("refusal"),
        )
        assert not (out / "db.sql").exists() and not (out / "att.bin").exists(), name  # no sink


# --- TC-182 (ST-002): HSTS on what the proxy answers itself -------------------------------------


def hsts_max_age(response: Any) -> int:
    """The max-age of the one Strict-Transport-Security header of a response (0 when absent)."""
    values = response.all("Strict-Transport-Security")
    assert len(values) == 1, values
    found = re.search(r"max-age=(\d+)", values[0])
    return int(found.group(1)) if found else 0


@pytest.mark.tc("TC-182")
def test_hsts_is_on_the_proxys_own_413_and_404_answers() -> None:
    """SEC-043, TC-182 "on every response": the 413 of ``request_body max_size`` and the 404 for
    /healthz are made by the proxy, not by Django, so the header must come from the Caddyfile."""
    tri = stack.logged_in("tri")
    item = stack.seed()["items"][2]
    cut = tri.request(
        "POST",
        f"/items/{item}/attachments",
        body=os.urandom(11_000_000),
        headers={"Content-Type": "application/octet-stream"},
    )
    health = stack.client().request("GET", "/healthz")
    seen = {"413 upload cut": cut, "404 healthz": health}
    assert (cut.status, health.status) == (413, 404)
    for label, response in seen.items():
        assert hsts_max_age(response) >= 31_536_000, (
            label,
            response.all("Strict-Transport-Security"),
        )


# --- TC-181 (ST-007): the TLS limits of the running proxy ---------------------------------------

AEAD_ECDHE = re.compile(r"^ECDHE-(ECDSA|RSA)-(AES(128|256)-GCM-SHA(256|384)|CHACHA20-POLY1305)")


def handshake(*options: str) -> tuple[bool, str]:
    """One ``openssl s_client`` handshake against the proxy: (succeeded, what it printed).

    SECLEVEL=0 lets this client offer TLS 1.0, TLS 1.1 and the weak suites that the case wants the
    server to refuse; without it the runner's own policy would stop the client before the server
    is asked, and a refusal would prove nothing. A refusal counts only when the server sent an
    alert (the output says so)."""
    done = stack.run(
        [
            "openssl",
            "s_client",
            "-brief",
            "-connect",
            f"{stack.public_host()}:8443",
            "-servername",
            stack.public_host(),
            "-CAfile",
            str(stack.stack_dir() / "ca.pem"),
            *options,
        ],
        input_text="",
        check=False,
        timeout=60,
    )
    output = f"{done.stdout}\n{done.stderr}"
    return "CONNECTION ESTABLISHED" in output, output


@pytest.mark.tc("TC-181")
def test_the_running_proxy_refuses_old_tls_and_weak_suites_and_offers_tls_13() -> None:
    legacy = "DEFAULT:@SECLEVEL=0"
    ok, output = handshake("-tls1_3")
    assert ok and "Protocol version: TLSv1.3" in output, output
    ok, output = handshake("-tls1_2")
    assert ok and "Protocol version: TLSv1.2" in output, output
    suite = re.search(r"Ciphersuite: (\S+)", output)
    assert suite is not None and AEAD_ECDHE.match(suite.group(1)), output
    refused = {
        "TLS 1.0": ("-tls1", "-cipher", legacy),
        "TLS 1.1": ("-tls1_1", "-cipher", legacy),
        "TLS 1.2, CBC suites only": ("-tls1_2", "-cipher", "ALL:!AESGCM:!CHACHA20:@SECLEVEL=0"),
        "TLS 1.2, GCM without ECDHE": (
            "-tls1_2",
            "-cipher",
            "AES128-GCM-SHA256:AES256-GCM-SHA384:DHE-RSA-AES128-GCM-SHA256:"
            "DHE-RSA-AES256-GCM-SHA384:DHE-RSA-CHACHA20-POLY1305:@SECLEVEL=0",
        ),
    }
    for label, options in refused.items():
        ok, output = handshake(*options)
        assert not ok, (label, output)
        assert "alert" in output.lower(), (
            label,
            "no server alert; the client may have stopped",
            output,
        )


def wait_until_the_app_answers(seconds: float = 240) -> None:
    deadline = time.monotonic() + seconds
    while True:
        try:
            if stack.client().request("GET", "/login").status == 200:
                return
        except OSError:
            pass
        assert time.monotonic() < deadline, "the app did not answer again after its restart"
        time.sleep(3)


@pytest.mark.tc("TC-182", "TC-086")
def test_the_proxys_502_with_the_app_stopped_carries_hsts_and_the_fixed_headers() -> None:
    """The proxy answers 502 itself when the app container is down (ST-002, VA-011). The app is
    started again at the end, whatever the result, because the browser tests and the scans that
    follow use this stack. Keep this test last in the file."""
    stack.compose("stop", "app")
    try:
        answer = stack.client().request("GET", "/login")
        assert answer.status == 502, answer.status
        fixed_headers(answer)
        assert hsts_max_age(answer) >= 31_536_000, answer.all("Strict-Transport-Security")
    finally:
        stack.compose("start", "app")
        wait_until_the_app_answers()
