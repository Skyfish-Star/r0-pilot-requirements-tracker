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


@pytest.mark.parametrize("name", ["start_stack.sh", "seed_stack.sh"])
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
