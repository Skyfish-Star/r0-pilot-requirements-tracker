"""Static checks of the deployment files (MOD-012, MOD-014, MOD-015, ADR-005, ADR-007, ADR-011).

Extra tests that map to no phase 4 TC. They read ``compose.yaml``, the ``Dockerfile``, the Caddy
configuration, the database init script, the lock files and the shell scripts and compare them
with the design, so a change that breaks a hardening rule fails the normal test job, not only the
compose job (which proves the stack itself, TC-197 and TC-202). Docker, Caddy and MariaDB are not
needed. Shell checks use ``bash`` when it works on this machine and are skipped otherwise.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from deploy import make_lock
from tracker.middleware import CONTENT_SECURITY_POLICY

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "src" / "deploy"
LONG_RUNNING = ("db", "app", "imgworker", "proxy", "maintenance", "backup")
ONE_SHOT = ("volinit", "migrate")


@pytest.fixture(scope="module")
def compose() -> dict[str, Any]:
    data = yaml.safe_load((ROOT / "compose.yaml").read_text("utf-8"))
    assert isinstance(data, dict)
    return data


@pytest.fixture(scope="module")
def services(compose: dict[str, Any]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = compose["services"]
    return result


def test_the_project_has_the_eight_services_of_the_design(services: dict[str, Any]) -> None:
    assert sorted(services) == sorted([*LONG_RUNNING, *ONE_SHOT])


def test_every_service_is_hardened_and_never_pulls(services: dict[str, dict[str, Any]]) -> None:
    for name, service in services.items():
        assert service["cap_drop"] == ["ALL"], name
        assert service["security_opt"] == ["no-new-privileges:true"], name
        assert service["read_only"] is True, name
        assert service["init"] is True, name
        assert service["pull_policy"] == "never", name
        assert not service.get("privileged"), name
        for key in ("mem_limit", "cpus", "pids_limit"):
            assert key in service, (name, key)
        mounts = [str(v) for v in service.get("volumes", [])]
        assert not [m for m in mounts if "docker.sock" in m], name


def test_only_volinit_has_a_capability_and_only_root_runs_as_root(
    services: dict[str, dict[str, Any]],
) -> None:
    for name, service in services.items():
        if name == "volinit":
            assert service["cap_add"] == ["CHOWN", "FOWNER"]
            assert service["user"] == "0:0"
            assert service["network_mode"] == "none"
        else:
            assert "cap_add" not in service, name
            uid = str(service["user"]).split(":")[0]
            assert uid.isdigit() and int(uid) >= 999, (name, service["user"])


def test_the_users_are_the_ones_of_adr_011(services: dict[str, dict[str, Any]]) -> None:
    users = {name: str(s["user"]) for name, s in services.items()}
    assert users == {
        "volinit": "0:0",
        "db": "999:999",
        "migrate": "10005:10005",
        "app": "10001:10001",
        "imgworker": "10002:10002",
        "proxy": "10006:10006",
        "maintenance": "10004:10004",
        "backup": "10003:10003",
    }


def test_only_the_proxy_publishes_ports_and_only_8080_and_8443(
    services: dict[str, dict[str, Any]],
) -> None:
    for name, service in services.items():
        if name != "proxy":
            assert "ports" not in service, name
    assert services["proxy"]["ports"] == ["8080:8080", "8443:8443"]


def test_the_networks_are_the_two_of_the_design_and_the_worker_has_none(
    compose: dict[str, Any], services: dict[str, dict[str, Any]]
) -> None:
    assert compose["networks"]["backend"]["internal"] is True
    assert "internal" not in compose["networks"]["edge"]
    for network in compose["networks"].values():
        assert network["ipam"]["config"][0]["subnet"].endswith("/24")
    assert services["imgworker"]["network_mode"] == "none"
    assert "networks" not in services["imgworker"]
    assert "ipv4_address" in services["proxy"]["networks"]["edge"]
    assert services["proxy"]["networks"].keys() == {"edge"}
    assert sorted(services["app"]["networks"]) == ["backend", "edge"]
    for name in ("db", "migrate", "maintenance", "backup"):
        assert services[name]["networks"] == ["backend"], name


def test_secrets_are_mounted_only_where_adr_007_says(services: dict[str, dict[str, Any]]) -> None:
    mounted = {name: sorted(s.get("secrets", [])) for name, s in services.items()}
    assert mounted == {
        "volinit": [],
        "proxy": [],
        "imgworker": [],
        "migrate": ["db_migrate_password"],
        "app": [
            "app_encryption_key",
            "db_app_password",
            "django_secret_key",
            "recovery_code_key",
        ],
        "db": [
            "db_app_password",
            "db_audit_retention_password",
            "db_backup_password",
            "db_maint_password",
            "db_migrate_password",
            "db_root_password",
        ],
        "maintenance": ["db_audit_retention_password", "db_maint_password"],
        "backup": ["backup_age_recipient", "backup_signing_key", "db_backup_password"],
    }


def test_no_secret_value_is_in_the_compose_file_or_the_environment(
    compose: dict[str, Any], services: dict[str, dict[str, Any]]
) -> None:
    secret_names = set(compose["secrets"])
    for name, definition in compose["secrets"].items():
        assert set(definition) == {"file"}, name
        assert definition["file"].endswith(f"/{name}"), name
    for name, service in services.items():
        for key, value in service.get("environment", {}).items():
            if key in ("CHECK_SECRETS", "CHECK_WRITABLE"):
                continue
            assert not re.search(r"(PASSWORD|SECRET|KEY)$", key) or key.endswith("_FILE"), (
                name,
                key,
            )
            assert not any(s in str(value) for s in secret_names) or str(value).startswith(
                "/run/secrets/"
            ), (name, key)


def test_every_secret_has_its_own_group_and_the_services_get_only_theirs(
    services: dict[str, dict[str, Any]],
) -> None:
    group_of = {
        "django_secret_key": "10101",
        "app_encryption_key": "10102",
        "db_app_password": "10103",
        "db_migrate_password": "10104",
        "recovery_code_key": "10105",
        "db_audit_retention_password": "10106",
        "db_maint_password": "10107",
        "db_backup_password": "10108",
        "db_root_password": "10109",
        "backup_age_recipient": "10110",
        "backup_signing_key": "10111",
    }
    script = (DEPLOY / "make_secrets.sh").read_text("utf-8")
    for name, gid in group_of.items():
        assert f"{name}:{gid}" in script, name
    for name, service in services.items():
        secret_groups = {g for g in map(str, service.get("group_add", [])) if g < "10120"}
        expected = {group_of[s] for s in service.get("secrets", [])}
        assert secret_groups == expected, name


def test_the_start_order_is_volinit_db_migrate_app_proxy(
    services: dict[str, dict[str, Any]],
) -> None:
    def after(name: str) -> dict[str, str]:
        return {k: v["condition"] for k, v in services[name]["depends_on"].items()}

    assert after("db") == {"volinit": "service_completed_successfully"}
    assert after("migrate") == {"db": "service_healthy"}
    assert after("app")["migrate"] == "service_completed_successfully"
    assert after("app")["db"] == "service_healthy"
    assert after("app")["volinit"] == "service_completed_successfully"
    assert after("proxy")["app"] == "service_healthy"
    assert services["migrate"]["restart"] == "no"
    assert services["volinit"]["restart"] == "no"
    for name in LONG_RUNNING:
        assert services[name]["restart"] == "unless-stopped", name
        assert "healthcheck" in services[name], name


def test_the_limits_are_the_adr_014_budget(services: dict[str, dict[str, Any]]) -> None:
    budget = {
        "db": ("1g", 2.0, 256),
        "app": ("1g", 2.0, 128),
        "imgworker": ("1280m", 1.0, 64),
        "volinit": ("16m", 0.25, 16),
        "proxy": ("256m", 1.0, 128),
        "backup": ("512m", 1.0, 64),
        "maintenance": ("256m", 0.5, 64),
        "migrate": ("384m", 1.0, 64),
    }
    for name, (memory, cpus, pids) in budget.items():
        assert (
            services[name]["mem_limit"],
            services[name]["cpus"],
            services[name]["pids_limit"],
        ) == (
            memory,
            cpus,
            pids,
        ), name


def test_the_volumes_and_their_mounts_follow_adr_011(services: dict[str, dict[str, Any]]) -> None:
    def mounts(name: str) -> set[str]:
        return {str(v) for v in services[name].get("volumes", [])}

    assert "attachments:/data/attachments" in mounts("app")
    assert "ledger:/ledger" in mounts("app")
    assert "backup_status:/backup_status:ro" in mounts("app")
    assert "imgsock:/imgsock" in mounts("app")
    assert mounts("imgworker") == {"imgsock:/imgsock"}
    assert "attachments:/data/attachments:ro" in mounts("backup")
    assert "ledger:/ledger:ro" in mounts("backup")
    assert "backup_status:/backup_status" in mounts("backup")
    assert mounts("maintenance") == {"attachments:/data/attachments", "proxy_logs:/var/log/caddy"}
    assert "proxy_logs:/var/log/caddy" in mounts("proxy")
    for service in ("proxy", "maintenance", "migrate", "db"):
        assert not any(m.startswith("backup_status") for m in mounts(service)), service
    assert not any("attachments" in m for m in mounts("proxy")), "SEC-039: not mounted in the proxy"


def test_the_environment_names_what_the_inc_10_to_13_hand_offs_expect(
    services: dict[str, dict[str, Any]],
) -> None:
    app = services["app"]["environment"]
    assert app["TRACKER_IMGWORKER_SOCKET"] == "/imgsock/imgworker.sock"
    assert app["TRACKER_ATTACHMENT_ROOT"] == "/data/attachments"
    assert app["TRACKER_LEDGER_PATH"] == "/ledger/anonymisations.jsonl"
    assert services["imgworker"]["environment"]["IMGWORKER_SOCKET"] == "/imgsock/imgworker.sock"
    assert services["imgworker"]["healthcheck"]["test"] == [
        "CMD",
        "python",
        "-m",
        "imgworker",
        "ping",
    ]
    maint = services["maintenance"]["environment"]
    assert maint["DJANGO_SETTINGS_MODULE"] == "tracker.settings_maint"
    assert maint["DB_MAINT_PASSWORD_FILE"] == "/run/secrets/db_maint_password"
    assert maint["DB_AUDIT_RETENTION_PASSWORD_FILE"] == "/run/secrets/db_audit_retention_password"
    assert maint["TRACKER_PROXY_LOG_DIR"] == "/var/log/caddy"
    assert (
        services["migrate"]["environment"]["DJANGO_SETTINGS_MODULE"] == "tracker.settings_migrate"
    )
    for name in LONG_RUNNING + ("migrate",):
        assert services[name]["environment"]["TZ"] == "UTC", name


def test_the_crontabs_run_at_the_times_of_the_design() -> None:
    assert re.search(
        r"^30 3 \* \* \* /deploy/maintenance-run\.sh$", _text("maintenance.crontab"), re.M
    )
    assert re.search(
        r"^30 1 \* \* \* python3 /deploy/backup_job\.py run$", _text("backup.crontab"), re.M
    )
    jobs = _text("maintenance-run.sh")
    assert "prune_audit prune_ops purge_removed_attachments purge_proxy_logs" in jobs


def _text(name: str) -> str:
    return (DEPLOY / name).read_text("utf-8")


# -- Dockerfile ---------------------------------------------------------------------------------
def test_every_base_image_is_pinned_by_tag_and_digest_and_every_download_by_checksum() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text("utf-8")
    sources = re.findall(r"^FROM (\S+)", dockerfile, re.M)
    external = [s for s in sources if s not in re.findall(r"^FROM \S+ AS (\S+)", dockerfile, re.M)]
    external = [s for s in external if not re.fullmatch(r"python-base|build-app|fetch-tools", s)]
    assert external, "no base image found"
    for image in external:
        assert re.fullmatch(r"[\w./-]+:[\w.-]+@sha256:[0-9a-f]{64}", image), image
    for compose_image in re.findall(
        r"image: (\S+@sha256:\S+)", (ROOT / "compose.yaml").read_text("utf-8")
    ):
        assert re.fullmatch(r"[\w./-]+:[\w.-]+@sha256:[0-9a-f]{64}", compose_image)
    adds = re.findall(r"^ADD (?:[^\n]*\\\n {4})*[^\n]*", dockerfile, re.M)
    assert len(adds) == 2  # age is built from source (CD-18), not downloaded
    for add in adds:
        assert re.search(r"--checksum=sha256:[0-9a-f]{64}", add), add
        assert "https://github.com/" in add
    assert not re.search(r":latest\b", dockerfile)


def test_each_image_runs_as_the_non_root_user_of_its_service() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text("utf-8")
    stages = re.split(r"^FROM ", dockerfile, flags=re.M)[1:]
    users = {}
    for stage in stages:
        name = re.search(r" AS (\S+)", stage.splitlines()[0])
        if name and name.group(1) in ("app", "imgworker", "backup"):
            users[name.group(1)] = re.findall(r"^USER (\S+)", stage, re.M)
    assert users == {
        "app": ["10001:10001"],
        "imgworker": ["10002:10002"],
        "backup": ["10003:10003"],
    }


def test_the_runtime_images_carry_no_pip_setuptools_or_bundled_wheels() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text("utf-8")
    stages = re.split(r"^FROM ", dockerfile, flags=re.M)[1:]
    for wanted in ("app", "imgworker"):
        stage = next(s for s in stages if s.splitlines()[0].endswith(f" AS {wanted}"))
        # The removal is part of the stage's last RUN (hadolint DL3059: no consecutive RUNs).
        marker = "rm -rf /opt/venv/"
        assert marker in stage, wanted
        removals = stage[stage.index(marker) : stage.index("USER ")]
        for path in (
            "/opt/venv/lib/python3.13/site-packages/pip",
            "/usr/local/lib/python3.13/site-packages/pip",
            "/usr/local/lib/python3.13/site-packages/setuptools",
            "/usr/local/lib/python3.13/ensurepip/_bundled",
            "/opt/venv/bin/pip",
        ):
            assert path in removals, (wanted, path)
        assert stage.index(marker) < stage.index("USER "), "removed as root, before USER"
    # Nothing in the project imports what is removed.
    for source in (ROOT / "src").rglob("*.py"):
        text = source.read_text("utf-8")
        assert not re.search(
            r"^\s*(import|from) (pip|setuptools|pkg_resources|ensurepip)", text, re.M
        ), source


def test_the_backup_image_has_no_gosu_and_age_is_built_from_source_by_a_pinned_go_image() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text("utf-8")
    stages = re.split(r"^FROM ", dockerfile, flags=re.M)[1:]
    by_name = {m.group(1): s for s in stages if (m := re.search(r" AS (\S+)", s.splitlines()[0]))}
    backup = by_name["backup"]
    assert "rm -f /usr/local/bin/gosu" in backup
    assert "build-age" in backup and "COPY --from=build-age" in backup
    go_stage = by_name["build-age"]
    assert re.match(r"golang:1\.27\.(\d+)-bookworm@sha256:[0-9a-f]{64} ", go_stage)
    assert int(re.match(r"golang:1\.27\.(\d+)", go_stage).group(1)) >= 3  # stdlib fixes of 1.27.3
    assert "CGO_ENABLED=0" in go_stage and "-trimpath" in go_stage
    assert "go install filippo.io/age/cmd/age@v1.3.2" in go_stage
    assert "go install filippo.io/age/cmd/age-keygen@v1.3.2" in go_stage
    assert "FiloSottile/age/releases" not in dockerfile, "no release binary of age"
    for script in ("entrypoint.sh", "backup-start.sh"):
        assert "gosu" not in (DEPLOY / script).read_text("utf-8")


def test_the_build_context_is_the_src_folder_and_no_secret_is_copied_into_an_image() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text("utf-8")
    ignored = (ROOT / "src" / ".dockerignore").read_text("utf-8").split()
    for needed in (
        "**/__pycache__",
        ".coverage",
        "staticfiles",
        "requirements-dev.txt",
        "**/secrets",
    ):
        assert needed in ignored, needed
    assert "-f Dockerfile -t <name> src" in dockerfile, "the build command is in the header"
    assert not re.search(r"^ENV .*(PASSWORD|SECRET_KEY|TOKEN)=", dockerfile, re.M)
    local_copies = [
        line.split()
        for line in dockerfile.replace("\\\n", " ").splitlines()
        if line.startswith("COPY ") and "--from=" not in line
    ]
    assert local_copies
    for words in local_copies:
        sources = [w for w in words[1:-1] if not w.startswith("--")]
        for source in sources:
            assert not source.startswith(("..", "/", "work", "tests", "secrets")), source


def test_the_app_image_ships_only_what_the_app_the_jobs_and_the_operator_commands_run() -> None:
    """SR-006, SEC-054: the app stage copies named packages, not the whole src folder."""
    dockerfile = (ROOT / "Dockerfile").read_text("utf-8")
    stages = re.split(r"^FROM ", dockerfile, flags=re.M)[1:]
    app = next(s for s in stages if s.splitlines()[0].endswith(" AS app"))
    copies = [
        line.split()
        for line in app.replace("\\\n", " ").splitlines()
        if line.startswith("COPY ") and "--from=" not in line
    ]
    sources = [w for words in copies for w in words[1:-1] if not w.startswith("--")]
    assert not [s for s in sources if s in (".", "./", "deploy", "deploy/")], "no bulk copy"
    for name in (
        "make_secrets.sh",
        "backup_job.py",
        "restore_verify.py",
        "verify_release.py",
        "make_lock.py",
        "Caddyfile",
        "configuration.md",
        "backup-start.sh",
        "backup.crontab",
    ):
        assert not [s for s in sources if s.endswith(name)], name
    assert not [s for s in sources if "lock" in s.split("/")], "no lock files in the app image"
    assert "deploy/gunicorn.conf.py" in sources
    for name in ("entrypoint.sh", "volinit.sh", "maintenance-start.sh", "maintenance-run.sh"):
        assert f"deploy/{name}" in sources, name
    # Every package of the project except deploy is copied, so a new app cannot be left out.
    packages = {
        p.name
        for p in (ROOT / "src").iterdir()
        if p.is_dir()
        and (p / "__init__.py").exists()
        and p.name not in {"deploy", "staticfiles", "secrets"}
    }
    copied = {s.rstrip("/") for s in sources if "/" not in s.rstrip("/") and s != "manage.py"}
    assert copied == packages
    assert "manage.py" in sources


def test_the_lock_files_match_requirements_and_pillow_is_only_in_the_worker_lock() -> None:
    pins = make_lock.read_pins((ROOT / "requirements.txt").read_text("utf-8"))
    names = {name.lower(): version for name, version in pins}
    app = _lock("app.txt")
    worker = _lock("worker.txt")
    assert "pillow" not in app
    assert set(worker) == {"pillow"}
    assert {**app, **worker} == names
    for text in (_text("lock/app.txt"), _text("lock/worker.txt")):
        for block in re.split(r"\n(?=\S)", text.split("\n", 2)[2].strip()):
            assert re.search(r"--hash=sha256:[0-9a-f]{64}", block), block[:40]


def _lock(name: str) -> dict[str, str]:
    return {
        m.group(1).lower(): m.group(2)
        for m in re.finditer(r"^([A-Za-z0-9._-]+)==(\S+) \\$", _text(f"lock/{name}"), re.M)
    }


# -- Caddy --------------------------------------------------------------------------------------
def _fields_block(text: str) -> list[str]:
    """The stripped lines of the first ``fields { ... }`` block in ``text``."""
    lines = [line.strip() for line in text.splitlines()]
    start = lines.index("fields {")
    depth, block = 0, []
    for line in lines[start:]:
        depth += line.count("{") - line.count("}")
        block.append(line)
        if depth == 0:
            return block
    raise AssertionError("unclosed fields block")


def test_the_runtime_log_and_the_access_log_use_the_same_filter_fields() -> None:
    # The global options block cannot import a snippet (it must come first), so the runtime log
    # repeats the (log_fields) snippet; both must mask and drop the same fields (SEC-048).
    caddy = _text("Caddyfile")
    snippet_start = caddy.index("\n(log_fields) {")  # the definition, not a mention in a comment
    global_block = caddy[:snippet_start]
    snippet = caddy[snippet_start : caddy.index("\n(security_headers) {")]
    assert "import log_fields" not in global_block
    assert _fields_block(global_block) == _fields_block(snippet)


def test_the_caddyfile_carries_the_settings_of_mod_014() -> None:
    caddy = _text("Caddyfile")
    for line in (
        "http_port 8080",
        "https_port 8443",
        "auto_https disable_redirects",
        "protocols tls1.2 tls1.3",
        "alt_http_port 8080",
        "alt_tlsalpn_port 8443",
        "roll_size 1MiB",
        "roll_keep_for 720h",
        "ipv4 24",
        "ipv6 48",
        "request>headers delete",
        'request>uri regexp "\\?.*"',
        "max_size 10500000",
        "max_size 1000000",
        "request_buffers 10500000",
        "read_header 10s",
        "read_body 60s",
        "redir https://{host}{uri} permanent",
        "header_up X-Forwarded-For {remote_host}",
        "header_up X-Forwarded-Proto https",
        '?Strict-Transport-Security "max-age=31536000"',
        "handle /_proxy_health",
        "respond 204",
        "handle /healthz",
    ):
        assert line in caddy, line
    assert "trusted_proxies" not in caddy.replace("No trusted_proxies", "")
    ciphers = re.search(r"^\s*ciphers (.+)$", caddy, re.M)
    assert ciphers is not None
    for suite in ciphers.group(1).split():
        assert re.fullmatch(
            r"TLS_ECDHE_(ECDSA|RSA)_WITH_(AES_(128|256)_GCM_SHA\d+|CHACHA20_POLY1305_SHA256)", suite
        )


def test_the_caddy_policy_text_equals_the_one_of_the_security_headers_middleware() -> None:
    caddy = _text("Caddyfile")
    assert f'?Content-Security-Policy "{CONTENT_SECURITY_POLICY}"' in caddy
    assert '?X-Content-Type-Options "nosniff"' in caddy
    assert '?Referrer-Policy "same-origin"' in caddy
    # Set-if-absent and deferred, so a header of the app (the attachment sandbox) is never replaced.
    block = re.search(r"\(security_headers\) \{.*?\n\}", caddy, re.S)
    assert block is not None
    assert "defer" in block.group(0)
    assert "\n\t\tContent-Security-Policy" not in block.group(0)


def test_the_site_address_is_the_public_name_from_the_environment() -> None:
    caddy = _text("Caddyfile")
    assert "{$TRACKER_PUBLIC_HOST}:8443 {" in caddy
    assert re.search(r"^http://\{\$TRACKER_PUBLIC_HOST\}:8080 \{$", caddy, re.M)
    assert not re.search(
        r"\b\w+\.(com|org|net|de|invalid|example)\b",
        caddy.replace("acme-v02.api.letsencrypt.org", ""),
    )


# -- database -----------------------------------------------------------------------------------
def test_the_database_accounts_and_grants_are_those_of_the_data_design() -> None:
    sql = _text("db/init/10-accounts.sh")
    grants = re.findall(r"^GRANT (.+?) ON (\S+) TO '(\w+)'@", sql, re.M)
    assert sorted(grants) == sorted(
        [
            ("SELECT, INSERT, UPDATE, DELETE", "tracker.*", "app"),
            ("SELECT, INSERT", "tracker_audit.*", "app"),
            ("SELECT, INSERT, UPDATE, DELETE", "tracker_ops.*", "app"),
            ("ALL PRIVILEGES", "tracker.*", "migrate"),
            ("ALL PRIVILEGES", "tracker_audit.*", "migrate"),
            ("ALL PRIVILEGES", "tracker_ops.*", "migrate"),
            ("SELECT, DELETE", "tracker_audit.*", "audit_retention"),
            ("SELECT, DELETE", "tracker_ops.*", "maint"),
            ("SELECT, SHOW VIEW, TRIGGER, LOCK TABLES", "tracker.*", "backup"),
            ("SELECT, SHOW VIEW, TRIGGER, LOCK TABLES", "tracker_audit.*", "backup"),
        ]
    )
    assert "WITH GRANT OPTION" not in sql
    assert "*.*" not in sql
    assert not re.search(r"IDENTIFIED BY '[^$']", sql), "no literal password"
    users = re.findall(r"^CREATE USER '(\w+)'@'\$\{account_host\}'", sql, re.M)
    assert users == ["app", "migrate", "audit_retention", "maint", "backup"]
    assert "MAX_USER_CONNECTIONS 30" in sql


def test_the_volume_ownership_is_the_table_of_adr_011() -> None:
    script = _text("volinit.sh")
    fixes = re.findall(r'^fix "\$VOL/(\w+(?:/\w+)?)" (\d+) (\d+) (\d+)$', script, re.M)
    assert sorted(fixes) == sorted(
        [
            ("attachments/incoming", "10001", "10120", "2770"),
            ("attachments", "10001", "10120", "2770"),
            ("dbdata", "999", "999", "0750"),
            ("ledger", "10001", "10121", "2750"),
            ("backup_status", "10003", "10122", "2750"),
            ("imgsock", "10002", "10123", "2770"),
            ("proxy_logs", "10006", "10124", "2770"),
            ("caddy_data", "10006", "10006", "0700"),
            ("caddy_config", "10006", "10006", "0700"),
        ]
    )


# -- shell scripts ------------------------------------------------------------------------------
def _bash() -> str | None:
    path = shutil.which("bash")
    if path is None:
        return None
    try:
        probe = subprocess.run(  # noqa: S603
            [path, "-c", "echo ok"], capture_output=True, text=True, timeout=20, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return path if probe.returncode == 0 and probe.stdout.strip() == "ok" else None


needs_bash = pytest.mark.skipif(_bash() is None, reason="no working bash on this machine")
SCRIPTS = (
    "entrypoint.sh",
    "volinit.sh",
    "maintenance-start.sh",
    "maintenance-run.sh",
    "backup-start.sh",
    "make_secrets.sh",
    "db/init/10-accounts.sh",
)


@needs_bash
@pytest.mark.parametrize("name", SCRIPTS)
def test_every_shell_script_has_valid_syntax_and_strict_mode(name: str) -> None:
    bash = _bash()
    assert bash is not None
    done = subprocess.run(  # noqa: S603
        [bash, "-n", (DEPLOY / name).as_posix()],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    text = (DEPLOY / name).read_text("utf-8")
    assert "eval " not in text
    if name != "db/init/10-accounts.sh":  # sourced by the image entrypoint, which owns the options
        assert re.search(r"^set -eu(o pipefail)?$", text, re.M), name


def _run_entrypoint(env: dict[str, str], *command: str) -> subprocess.CompletedProcess[str]:
    bash = _bash()
    assert bash is not None
    return subprocess.run(  # noqa: S603
        [bash, (DEPLOY / "entrypoint.sh").as_posix(), *command],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env={"PATH": "/usr/bin:/bin:/mingw64/bin:/usr/local/bin", **env},
    )


@needs_bash
def test_the_entrypoint_check_stops_on_a_missing_or_empty_secret_and_an_unwritable_volume(
    tmp_path: Path,
) -> None:
    good = tmp_path / "good"
    good.write_text("generated-value\n", encoding="utf-8")
    empty = tmp_path / "empty"
    empty.write_text("", encoding="utf-8")
    volume = tmp_path / "volume"
    volume.mkdir()
    ok = _run_entrypoint(
        {"CHECK_SECRETS": f"{good.as_posix()}\n", "CHECK_WRITABLE": f"{volume.as_posix()}\n"},
        "echo",
        "started",
    )
    assert (ok.returncode, ok.stdout.strip()) == (0, "started")
    assert list(volume.iterdir()) == []  # the probe file is removed

    missing = _run_entrypoint({"CHECK_SECRETS": (tmp_path / "nope").as_posix()}, "echo", "x")
    assert missing.returncode == 78
    assert "nope" in missing.stderr
    assert "started" not in missing.stdout

    blank = _run_entrypoint({"CHECK_SECRETS": empty.as_posix()}, "echo", "x")
    assert blank.returncode == 78
    assert "empty" in blank.stderr

    no_volume = _run_entrypoint({"CHECK_WRITABLE": (tmp_path / "gone").as_posix()}, "echo", "x")
    assert no_volume.returncode == 78
    assert "not mounted" in no_volume.stderr

    no_command = _run_entrypoint({})
    assert no_command.returncode == 78
    assert "generated-value" not in ok.stderr + missing.stderr + blank.stderr  # no content shown


@pytest.mark.tc("TC-013")
def test_gunicorn_pins_header_map_so_underscore_headers_never_reach_the_app() -> None:
    """ST-010, THR-035, SEC-067: Caddy replaces ``X-Forwarded-For`` but passes ``X_Forwarded_For``
    on unchanged, and a WSGI server may map it to ``HTTP_X_FORWARDED_FOR``, which the app trusts
    from the proxy's address. gunicorn drops such headers by its default ``header_map``; the
    setting is pinned to ``"drop"`` in the configuration so that a change of the default cannot
    reopen address forging. The check reads the assignment from the file, without importing
    gunicorn."""
    import ast

    tree = ast.parse((DEPLOY / "gunicorn.conf.py").read_text("utf-8"))
    values = [
        node.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == "header_map" for target in node.targets
        )
    ]
    assert len(values) == 1, "gunicorn.conf.py must set header_map exactly once"
    assert isinstance(values[0], ast.Constant) and values[0].value == "drop", ast.dump(values[0])
