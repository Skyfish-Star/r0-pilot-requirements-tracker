"""Checks of the stack harness that need no Docker (phase 5, batch 5).

The stack tests themselves run only in the CI job ``stack``. What can be proved here is proved
here: the CI copy of the Caddyfile differs from the production file in the ``issuer acme`` block
alone (VD-02) and is never written into ``src/``; the compose override changes only the Caddyfile
mount of the proxy; the shell scripts have valid syntax and strict mode; the workflow wires the
artifact, the ``stack`` job, its pinned actions and its permissions; the seed script holds no
fixed password; and the HTTP client of the stack tests keeps cookies, the Origin header and the
form and multipart bodies right (against a local HTTP server).
"""

from __future__ import annotations

import difflib
import http.server
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pyotp
import pytest
import yaml

from stack_client import Client

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / ".github" / "scripts"
CADDYFILE = ROOT / "src" / "deploy" / "Caddyfile"


def load_maker() -> Any:
    spec = importlib.util.spec_from_file_location(
        "make_ci_caddyfile", SCRIPTS / "make_ci_caddyfile.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- the CI copy of the Caddyfile ----------------------------------------------------------------


def test_the_ci_caddyfile_differs_from_the_real_one_in_the_issuer_block_alone() -> None:
    maker = load_maker()
    real = CADDYFILE.read_text("utf-8")
    copy = maker.make(real)
    removed, added = [], []
    for line in difflib.unified_diff(real.splitlines(), copy.splitlines(), lineterm="", n=0):
        if line.startswith(("---", "+++", "@@")):
            continue
        (removed if line.startswith("-") else added).append(line[1:])
    block = re.search(r"^\t\tissuer acme \{\n.*?^\t\t\}\n", real, re.S | re.M)
    assert block is not None
    assert removed == block.group(0).splitlines()
    assert added == ["\t\tissuer internal"]
    assert "issuer acme" not in copy and "letsencrypt" not in copy


def test_the_maker_refuses_a_file_without_exactly_one_issuer_block() -> None:
    maker = load_maker()
    with pytest.raises(ValueError):
        maker.make("example.org {\n\ttls {\n\t}\n}\n")
    doubled = CADDYFILE.read_text("utf-8") * 2
    with pytest.raises(ValueError):
        maker.make(doubled)


def test_the_maker_writes_outside_src_and_never_inside_it(tmp_path: Path) -> None:
    script = SCRIPTS / "make_ci_caddyfile.py"
    target = tmp_path / "ci" / "Caddyfile.ci"
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, str(script), str(CADDYFILE), str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "issuer internal" in target.read_text("utf-8")
    inside = ROOT / "src" / "deploy" / "Caddyfile.ci-must-not-exist"
    refused = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, str(script), str(CADDYFILE), str(inside)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert refused.returncode == 2 and not inside.exists()
    same = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, str(script), str(CADDYFILE), str(CADDYFILE)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert same.returncode == 2


# --- the compose override and the scripts --------------------------------------------------------


def test_the_compose_override_changes_only_the_caddyfile_mount_of_the_proxy() -> None:
    override = yaml.safe_load((ROOT / ".github" / "stack" / "compose.ci.yaml").read_text("utf-8"))
    assert list(override) == ["services"] and list(override["services"]) == ["proxy"]
    assert list(override["services"]["proxy"]) == ["volumes"]
    (mount,) = override["services"]["proxy"]["volumes"]
    assert mount.endswith(":/etc/caddy/Caddyfile:ro") and mount.startswith("${TRACKER_CI_CADDYFILE")
    real = yaml.safe_load((ROOT / "compose.yaml").read_text("utf-8"))
    targets = [str(v).split(":")[1] for v in real["services"]["proxy"]["volumes"]]
    assert "/etc/caddy/Caddyfile" in targets  # the override replaces this mount and no other


@pytest.mark.parametrize(
    "name", ["start_stack.sh", "seed_stack.sh", "dast_stack.sh", "uat_stack.sh"]
)
def test_the_stack_scripts_have_strict_mode_and_valid_syntax(name: str) -> None:
    text = (SCRIPTS / name).read_text("utf-8")
    assert text.startswith("#!/bin/bash\n") and "\nset -euo pipefail\n" in text
    assert "\r" not in text
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash is not available")
    checked = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [bash, "-n", str(SCRIPTS / name)], capture_output=True, text=True, check=False
    )
    assert checked.returncode == 0, checked.stderr


def test_the_seed_script_holds_no_fixed_password() -> None:
    text = (SCRIPTS / "seed_stack.py").read_text("utf-8")
    compile(text, "seed_stack.py", "exec")
    assert not re.search(r"(?i)password\s*=\s*[\"'][^\"']+[\"']", text)
    assert "secrets.token_urlsafe" in text and "hash_password(" in text


# --- the workflow --------------------------------------------------------------------------------


def test_the_workflow_wires_the_artifact_and_the_stack_job() -> None:
    raw = (ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8")
    workflow = yaml.safe_load(raw)
    jobs = workflow["jobs"]
    assert {"checks", "images", "stack"} <= set(jobs)
    stack = jobs["stack"]
    assert stack["needs"] == "images" and stack["permissions"] == {"contents": "read"}
    assert "${{ secrets." not in raw  # no repository secret anywhere in the workflow
    for job in jobs.values():
        for step in job["steps"]:
            used = step.get("uses")
            if used:
                assert re.search(r"@[0-9a-f]{40}( |$)", used + " "), used  # pinned by commit SHA
    uploads = [s for s in jobs["images"]["steps"] if "upload-artifact" in str(s.get("uses", ""))]
    assert [u["with"]["name"] for u in uploads if u["with"]["name"] == "release-images"]
    downloads = [s for s in stack["steps"] if "download-artifact" in str(s.get("uses", ""))]
    assert len(downloads) == 1 and downloads[0]["with"]["name"] == "release-images"
    commands = "\n".join(str(s.get("run", "")) for s in stack["steps"])
    assert "start_stack.sh" in commands and "seed_stack.sh" in commands
    assert commands.index("-k fresh_stack") < commands.index("seed_stack.sh")
    by_name = {s.get("name", ""): s for s in stack["steps"]}
    for name in ("Seed the test users and items", "Stack tests"):  # run after a failed step
        assert (
            "!cancelled()" in by_name[name]["if"]
            and "steps.start.conclusion" in by_name[name]["if"]
        )
    assert "if" not in by_name["Stack tests on the fresh stack (TC-061)"]  # ordered after the start
    assert not [s for s in stack["steps"] if "continue-on-error" in s]  # a failure stays a failure
    assert "down --volumes" in commands
    teardown = [s for s in stack["steps"] if s.get("name", "").startswith("Tear the stack down")]
    assert teardown and teardown[0]["if"] == "always()"
    checks = "\n".join(str(s.get("run", "")) for s in jobs["checks"]["steps"])
    assert ".github/scripts/*.sh" in checks  # the new scripts are shellchecked
    assert stack["env"]["TRACKER_STACK_TESTS"] == "1"
    # The browser tests run on the same seeded stack, after the stack tests (profile command).
    e2e = [s for s in stack["steps"] if "End-to-end" in s.get("name", "")]
    assert len(e2e) == 1 and "!cancelled()" in e2e[0]["if"] and "continue-on-error" not in e2e[0]
    assert "--browser chromium --browser firefox" in e2e[0]["run"] and "-m e2e" in e2e[0]["run"]
    assert (
        "--base-url" in e2e[0]["run"] and "--tracing" not in e2e[0]["run"]
    )  # no trace: typed values
    assert e2e[0]["env"]["TRACKER_E2E_TESTS"] == "1"
    installs = [s for s in stack["steps"] if "playwright install" in str(s.get("run", ""))]
    assert len(installs) == 1 and "--with-deps chromium firefox" in installs[0]["run"]
    names = [s.get("name", s.get("uses", "")) for s in stack["steps"]]
    assert names.index("Stack tests") < names.index(e2e[0]["name"])
    screenshots = [s for s in stack["steps"] if s.get("with", {}).get("name") == "e2e-screenshots"]
    assert len(screenshots) == 1 and screenshots[0]["if"] == "failure()"


# --- the HTTP client of the stack tests ----------------------------------------------------------


class Echo(http.server.BaseHTTPRequestHandler):
    seen: list[dict[str, Any]] = []

    def _answer(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        Echo.seen.append(
            {"method": self.command, "path": self.path, "headers": dict(self.headers), "body": body}
        )
        self.send_response(200)
        self.send_header("Set-Cookie", "__Host-sessionid=abc123; Path=/; Secure; HttpOnly")
        self.send_header("Set-Cookie", "other=1; Path=/")
        payload = b'<meta name="csrf-token" content="tok-xyz">'
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = do_POST = _answer  # noqa: N815

    def log_message(self, *args: object) -> None:
        return


def test_the_client_keeps_cookies_origin_forms_and_files() -> None:
    server = http.server.HTTPServer(("127.0.0.1", 0), Echo)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        Echo.seen.clear()
        port = server.server_address[1]
        visitor = Client(
            scheme="http",
            host="127.0.0.1",
            port=port,
            host_header="localhost",
            origin="https://localhost",
            extra_headers={"X-Forwarded-Proto": "https"},
        )
        first = visitor.request("GET", "/login")
        assert first.status == 200 and first.all("set-cookie")[1].startswith("other=1")
        assert visitor.csrf_token("/login") == "tok-xyz"
        assert visitor.cookies == {"__Host-sessionid": "abc123", "other": "1"}
        visitor.login("name", "pass word")
        posted = Echo.seen[-1]
        assert posted["method"] == "POST" and posted["headers"]["Origin"] == "https://localhost"
        assert posted["headers"]["Host"] == "localhost"
        assert "__Host-sessionid=abc123" in posted["headers"]["Cookie"]
        assert posted["headers"]["X-Forwarded-Proto"] == "https"
        assert b"login_name=name" in posted["body"] and b"password=pass+word" in posted["body"]
        assert b"csrfmiddlewaretoken=tok-xyz" in posted["body"]
        visitor.upload("/up", "a.png", b"\x89PNG-bytes", "image/png", token="tok-xyz")
        sent = Echo.seen[-1]
        boundary = sent["headers"]["Content-Type"].split("boundary=")[1]
        assert sent["body"].startswith(f"--{boundary}\r\n".encode())
        assert b'name="csrfmiddlewaretoken"\r\n\r\ntok-xyz' in sent["body"]
        assert b'name="file"; filename="a.png"' in sent["body"] and b"\x89PNG-bytes" in sent["body"]
        assert sent["body"].endswith(f"\r\n--{boundary}--\r\n".encode())
    finally:
        server.shutdown()
        thread.join(5)
    assert (
        json.dumps(Echo.seen[0]["headers"].get("Cookie")) == "null"
    )  # nothing before the first reply


# --- the DAST runs (phase 5, batch 7, VD-05) -----------------------------------------------------


def test_the_seed_script_makes_the_two_dast_accounts() -> None:
    text = (SCRIPTS / "seed_stack.py").read_text("utf-8")
    assert '("dast_user", "Reporter", {})' in text
    assert '("dast_admin", "Admin", {"totp_enabled": True})' in text


def test_the_workflow_runs_the_zap_baseline_after_the_e2e_tests_and_keeps_its_reports() -> None:
    stack = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))["jobs"][
        "stack"
    ]
    steps = stack["steps"]
    names = [s.get("name", s.get("uses", "")) for s in steps]
    (dast,) = [s for s in steps if s.get("id") == "dast"]
    assert "dast_stack.sh" in dast["run"] and "continue-on-error" not in dast
    assert "!cancelled()" in dast["if"] and "steps.start.conclusion" in dast["if"]
    assert names.index(next(n for n in names if "End-to-end" in n)) < names.index(dast["name"])
    (upload,) = [s for s in steps if s.get("with", {}).get("name") == "dast-reports"]
    assert "!cancelled()" in upload["if"] and "steps.start.conclusion" in upload["if"]
    assert upload["with"]["path"] == "${{ runner.temp }}/dast"
    assert names.index(dast["name"]) < steps.index(upload) <= len(steps)


def test_the_dast_script_pins_the_image_scans_passively_and_never_shows_the_cookie() -> None:
    text = (SCRIPTS / "dast_stack.sh").read_text("utf-8")
    assert re.search(r"^zap_image=ghcr\.io/zaproxy/zaproxy@sha256:[0-9a-f]{64}$", text, re.M)
    assert text.count("zap-baseline.py") >= 2 and "zap-full-scan" not in text
    assert "zap-api-scan" not in text
    assert "--network host" in text
    assert "set -x" not in text and "xtrace" not in text
    # The cookie is passed by name (no value on the docker command line), masked and scrubbed.
    assert "--env DAST_COOKIE " in text and not re.search(r"--env \w+=", text)
    assert "::add-mask::" in text and "[session]" in text
    # Each of the three runs, in the order: no session, Reporter, Admin.
    runs = re.findall(r"^run_zap (\S+) ", text, re.M)
    assert runs == ["dast-unauthenticated", "dast-reporter", "dast-admin"]
    assert 'dast_session.py" dast_user' in text and 'dast_session.py" dast_admin' in text
    # The exit codes: 0 passes, 2 (WARN) is an annotation, everything else fails the script.
    assert "::warning::" in text and "failed=1" in text and 'exit "$failed"' in text
    assert "zap-rules" not in text  # no rules file: every rule stays at its default


class FakeVisitor:
    """A client that answers like the login of the app, and records what it was sent."""

    def __init__(self, *, two_steps: bool, ok: bool = True) -> None:
        self.two_steps, self.ok = two_steps, ok
        self.cookies: dict[str, str] = {}
        self.posts: list[tuple[str, dict[str, str]]] = []

    def login(self, name: str, password: str) -> Any:
        self.posts.append(("/login", {"login_name": name}))
        if not self.ok:
            return type("R", (), {"status": 200, "header": lambda self, n: None})()
        where = "/login/code" if self.two_steps else "/"
        if not self.two_steps:
            self.cookies["__Host-sessionid"] = "session-value-one"
        return type("R", (), {"status": 302, "header": lambda self, n: where})()

    def csrf_token(self, path: str) -> str:
        return "token"

    def request(self, method: str, path: str, *, form: dict[str, str] | None = None) -> Any:
        if method == "POST":
            assert form is not None and path == "/login/code"
            self.posts.append((path, {"code": form["code"]}))
            self.cookies["__Host-sessionid"] = "session-value-two"
            return type("R", (), {"status": 302})()
        return type("R", (), {"status": 200})()


def load_session() -> Any:
    spec = importlib.util.spec_from_file_location("dast_session", SCRIPTS / "dast_session.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_dast_session_script_logs_in_and_returns_only_the_cookie(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = load_session()
    secret = pyotp.random_base32()  # generated for the test
    accounts = {
        "dast_user": {"login": "l1", "password": "generated-1", "totp": None},
        "dast_admin": {"login": "l2", "password": "generated-2", "totp": secret},
    }
    monkeypatch.setattr(session.stack, "user", lambda key: accounts[key])
    monkeypatch.setattr(session.stack, "reset_limits", lambda: None)

    plain = FakeVisitor(two_steps=False)
    monkeypatch.setattr(session.stack, "client", lambda: plain)
    assert session.main("dast_user") == "__Host-sessionid=session-value-one"
    assert [path for path, _ in plain.posts] == ["/login"]  # no second step for the Reporter

    admin = FakeVisitor(two_steps=True)
    monkeypatch.setattr(session.stack, "client", lambda: admin)
    assert session.main("dast_admin") == "__Host-sessionid=session-value-two"
    code = dict(admin.posts)["/login/code"]["code"]
    assert re.fullmatch(r"\d{6}", code)  # a TOTP code, computed from the seeded secret

    refused = FakeVisitor(two_steps=False, ok=False)
    monkeypatch.setattr(session.stack, "client", lambda: refused)
    with pytest.raises(SystemExit) as error:
        session.main("dast_user")
    assert "generated-1" not in str(error.value)  # a failure never names the password
    with pytest.raises(SystemExit):
        session.main("somebody-else")


def test_the_stack_host_has_a_dot_and_resolves_to_the_runner() -> None:
    """VD-08: a TLS client sends the name (SNI) only for a name with a dot."""
    stack = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))["jobs"][
        "stack"
    ]
    assert stack["env"]["TRACKER_PUBLIC_HOST"] == "tracker.localhost"
    first = stack["steps"][0]  # before anything starts or is pulled
    assert "/etc/hosts" in first["run"] and "$TRACKER_PUBLIC_HOST" in first["run"]
    assert "127.0.0.1" in first["run"] and "resolved" not in first["run"]  # not the resolver
    dast = (SCRIPTS / "dast_stack.sh").read_text("utf-8")
    assert '--add-host "$TRACKER_PUBLIC_HOST:127.0.0.1"' in dast
    for step in stack["steps"]:  # no step builds an address from a bare "localhost"
        assert "https://localhost" not in str(step.get("run", ""))


# --- the Codespace of the UAT run (phase 5, VD-01) -----------------------------------------------


def strip_jsonc(text: str) -> str:
    """The text of a JSON file with // comments, which devcontainer.json allows, taken out. A
    // inside a string (a URL) stays."""
    out: list[str] = []
    in_string = escaped = False
    i = 0
    while i < len(text):
        char = text[i]
        if in_string:
            out.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
            out.append(char)
        elif text.startswith("//", i):
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        else:
            out.append(char)
        i += 1
    return "".join(out)


def devcontainer() -> dict[str, Any]:
    text = (ROOT / ".devcontainer" / "devcontainer.json").read_text("utf-8")
    parsed: dict[str, Any] = json.loads(strip_jsonc(text))
    return parsed


def test_the_devcontainer_forwards_only_the_https_port_and_pins_its_parts() -> None:
    config = devcontainer()
    assert config["forwardPorts"] == [8443]
    attributes = config["portsAttributes"]["8443"]
    assert attributes["protocol"] == "https" and attributes["label"] == "Tracker (UAT)"
    assert attributes["onAutoForward"] == "notify"
    assert "visibility" not in attributes and "public" not in json.dumps(config["portsAttributes"])
    assert re.search(r"@sha256:[0-9a-f]{64}$", config["image"])  # the base image has a digest
    (feature,) = config["features"]
    assert re.fullmatch(r"ghcr\.io/devcontainers/features/docker-in-docker:\d+\.\d+\.\d+", feature)
    needs = config["hostRequirements"]
    assert needs["cpus"] >= 4 and needs["memory"] == "16gb"
    for hook, mode in (("postCreateCommand", "setup"), ("postStartCommand", "resume")):
        assert config[hook] == f"bash .github/scripts/uat_stack.sh {mode}"
    assert (ROOT / ".github" / "scripts" / "uat_stack.sh").is_file()
    raw = (ROOT / ".devcontainer" / "devcontainer.json").read_text("utf-8")
    assert "ssdlc.json" in raw and "outside the code paths" in raw  # the file says why it is there


def test_the_uat_script_keeps_every_secret_outside_the_repository_and_shows_no_password() -> None:
    text = (SCRIPTS / "uat_stack.sh").read_text("utf-8")
    assert 'home_dir="$HOME/uat-stack"' in text and '"$root"/*)' in text  # the guard
    for name in ("TRACKER_SECRETS_DIR", "TRACKER_BACKUP_DIR", "TRACKER_CI_CADDYFILE"):
        assert re.search(rf'export {name}="\$home_dir/', text), name
    host = '"${CODESPACE_NAME}-8443.${GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN}"'
    assert f"TRACKER_PUBLIC_HOST={host}" in text
    assert "set -x" not in text and "xtrace" not in text
    fixed = r"(?i)(password|secret|token|key)\w*\s*=\s*[\"'][A-Za-z0-9+/_-]{8,}[\"']"
    assert not re.search(fixed, text)
    # The temporary password lives in one variable and goes to the terminal only: no redirect of
    # that variable into a file, no tee.
    assert "tee " not in text and not re.search(r'"\$output"\s*>(?!&)', text)
    assert "create_first_admin" in text and "admin.sample" in text
    assert "--insecure" in text and "csrfmiddlewaretoken" in text  # the host name is checked


def test_the_uat_script_refuses_a_missing_codespace_or_a_folder_inside_the_repository(
    tmp_path: Path,
) -> None:
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash is not available")
    script = str(SCRIPTS / "uat_stack.sh")

    def run(*args: str, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - fixed argv, no shell
            [bash, script, *args], capture_output=True, text=True, check=False, env=env
        )

    assert run().returncode == 2  # no mode
    outside = run("setup", HOME=str(tmp_path), PATH="/usr/bin:/bin")
    assert outside.returncode != 0 and "CODESPACE_NAME" in outside.stderr
    codespace = {
        "CODESPACE_NAME": "example-codespace",
        "GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN": "app.github.dev",
        "PATH": "/usr/bin:/bin",
    }
    inside = run("setup", HOME=str(ROOT / ".devcontainer"), **codespace)
    assert inside.returncode == 2 and "inside the repository" in inside.stderr


# --- the UAT copy of the Caddyfile and the proxy reload (VD-11) ---------------------------------


def changed_lines(before: str, after: str) -> tuple[list[str], list[str]]:
    removed, added = [], []
    for line in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0):
        if line.startswith(("---", "+++", "@@")):
            continue
        (removed if line.startswith("-") else added).append(line[1:])
    return removed, added


def test_the_uat_copy_differs_from_the_ci_copy_in_exactly_the_four_changes() -> None:
    maker = load_maker()
    real = CADDYFILE.read_text("utf-8")
    ci_copy, uat_copy = maker.make(real), maker.make_uat(real)
    removed, added = changed_lines(ci_copy, uat_copy)
    assert sorted(removed) == sorted(["{$TRACKER_PUBLIC_HOST}:8443 {", "\t\tstrict_sni_host on"])
    assert sorted(added) == sorted(
        [
            "{$TRACKER_PUBLIC_HOST}:8443, localhost:8443 {",
            "\tdefault_sni {$TRACKER_PUBLIC_HOST}",
            "\t\tstrict_sni_host insecure_off",
            "\t\t\theader_up Host {$TRACKER_PUBLIC_HOST}",  # VD-13, in both reverse proxies
            "\t\t\theader_up Host {$TRACKER_PUBLIC_HOST}",
            "\t\t\t" + maker.FORWARDER_ORIGIN,  # VD-14, in both reverse proxies
            "\t\t\t" + maker.FORWARDER_ORIGIN,
            "\t\t\t" + maker.FORWARDER_REFERER,
            "\t\t\t" + maker.FORWARDER_REFERER,
        ]
    )
    # Against the real file: the issuer block, and nothing but the same changes.
    real_removed, real_added = changed_lines(real, uat_copy)
    assert len(real_removed) == len(changed_lines(real, ci_copy)[0]) + 2
    assert len(real_added) == len(changed_lines(real, ci_copy)[1]) + 9
    assert "issuer acme" not in uat_copy and uat_copy.count("issuer internal") == 1
    assert ci_copy == maker.make(real)  # the CI mode is what it was


def test_each_uat_change_needs_exactly_one_anchor() -> None:
    maker = load_maker()
    real = CADDYFILE.read_text("utf-8")
    nl, tab = "\n", "\t"
    lines = (
        tab + tab + "strict_sni_host on",
        tab + "https_port 8443",
        nl + "{$TRACKER_PUBLIC_HOST}:8443 {",
    )
    for line in lines:
        assert real.count(line) == 1, line
        missing = real.replace(line, line.replace("8443", "8444").replace(" on", " maybe"))
        with pytest.raises(ValueError):
            maker.make_uat(missing)
        with pytest.raises(ValueError):
            maker.make_uat(real.replace(line, line + line))  # the anchor twice


def test_the_origin_map_touches_only_the_forwarders_localhost_origin() -> None:
    maker = load_maker()
    for rule in (maker.FORWARDER_ORIGIN, maker.FORWARDER_REFERER):
        field, find, replace = rule.split()[1:]
        assert find.startswith("^https://localhost:8443")  # anchored: one exact origin only
        assert replace.startswith("https://{$TRACKER_PUBLIC_HOST}")
    assert maker.FORWARDER_ORIGIN.endswith("$ https://{$TRACKER_PUBLIC_HOST}")  # whole value


def test_the_host_change_needs_exactly_one_anchor_per_reverse_proxy() -> None:
    maker = load_maker()
    real = CADDYFILE.read_text("utf-8")
    line = "\t\t\theader_up X-Forwarded-Proto https\n"
    assert real.count(line) == maker.REVERSE_PROXIES == 2
    with pytest.raises(ValueError):
        maker.make_uat(real.replace(line, "", 1))  # one reverse proxy without the anchor
    with pytest.raises(ValueError):
        maker.make_uat(real.replace(line, line + line, 1))  # a third anchor


def test_the_uat_maker_writes_outside_src_and_refuses_the_inside(tmp_path: Path) -> None:
    script = SCRIPTS / "make_ci_caddyfile.py"
    target = tmp_path / "uat" / "Caddyfile.ci"
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, str(script), "--uat", str(CADDYFILE), str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    text = target.read_text("utf-8")
    assert "localhost:8443" in text and "default_sni" in text
    assert "strict_sni_host insecure_off" in text
    ci_target = tmp_path / "ci" / "Caddyfile.ci"
    subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, str(script), str(CADDYFILE), str(ci_target)], check=True
    )
    assert "localhost" not in ci_target.read_text("utf-8").replace("localhost:8443", "")
    assert "strict_sni_host on" in ci_target.read_text("utf-8")  # the CI copy is unchanged
    inside = ROOT / "src" / "deploy" / "Caddyfile.uat-must-not-exist"
    refused = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, str(script), "--uat", str(CADDYFILE), str(inside)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert refused.returncode == 2 and not inside.exists()


def test_the_uat_script_has_a_reload_mode_that_restarts_the_proxy_alone() -> None:
    text = (SCRIPTS / "uat_stack.sh").read_text("utf-8")
    assert "setup | resume | reload-proxy) ;;" in text
    assert "compose up --detach --force-recreate --no-deps proxy" in text
    assert "--uat /repo/src/deploy/Caddyfile" in text
    assert text.count("make_caddyfile") >= 3  # defined, used by setup and by reload-proxy
    # The forwarder's forms: TLS to localhost, and to the bare address (no SNI), with the Host.
    assert 'https://localhost:8443/login"' in text and 'https://127.0.0.1:8443/login"' in text
    # VD-13: the forwarder's Host is localhost:8443, and the check sends exactly that.
    assert '--header "Host: localhost:8443"' in text
    # VD-14: the forwarder's Origin is sent, and a foreign Origin must still be refused.
    assert '--header "Origin: https://localhost:8443"' in text
    assert '--header "Origin: https://uat-check.invalid"' in text
    assert '--header "Host: $TRACKER_PUBLIC_HOST" "https://localhost:8443' not in text
    assert text.count(r"echo \"https://\${CODESPACE_NAME}-8443.") >= 3  # the tip in every banner
    # The environment is derived before any mode runs, so a plain terminal needs nothing set.
    assert text.index("export TRACKER_PUBLIC_HOST=") < text.index('if [ "$mode" = reload-proxy ]')
    assert text.index("export TRACKER_CI_CADDYFILE=") < text.index("compose up --detach")


def test_the_reload_mode_is_refused_outside_a_codespace(tmp_path: Path) -> None:
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash is not available")
    script = str(SCRIPTS / "uat_stack.sh")
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [bash, script, "reload-proxy"],
        capture_output=True,
        text=True,
        check=False,
        env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
    )
    assert done.returncode != 0 and "CODESPACE_NAME" in done.stderr
    assert "usage" not in done.stderr  # the mode itself is known
