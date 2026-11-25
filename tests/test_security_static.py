"""Phase 5 checks that need no browser, no stack and (except one) no database.

TC-061 (no seeded account, no default credential), TC-088 (no inline style, no ``data:`` image the
CSP would block, no Bootstrap ``data-bs-`` attribute), TC-089 (``verify_release`` refuses a release
whose SBOM lacks a required item), TC-165 (no contact data in the account table or the forms) and
TC-309 (no code updates an ``action_token`` or ``upload_attempt`` row).

Each scan has a guard test that feeds the scanner a forbidden example, so a scanner that silently
matches nothing cannot pass.

Open parts, proved by other tests (see ``05-validation/validation-report.md``):
TC-061 also needs the logins on a fresh stack and a search of the built image; TC-088 also needs
the rendered pages of every screen. They are added in later batches and carry the same TC tags.
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

import credential_scan
from deploy import verify_release as vr

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"


def _python_sources() -> Iterator[Path]:
    """Every project Python file under src/ (not the tests, the virtual environment or builds)."""
    for path in sorted(SRC.rglob("*.py")):
        parts = path.relative_to(SRC).parts
        if parts[0] in {"staticfiles", "__pycache__"} or "__pycache__" in parts:
            continue
        yield path


def _templates() -> list[Path]:
    return sorted(p for p in SRC.glob("*/templates/**/*.html") if "staticfiles" not in p.parts)


def _project_static_files() -> list[Path]:
    """Files under the vendored/own static folder, without the third-party minified Bootstrap."""
    static = SRC / "static_client" / "static"
    return sorted(p for p in static.rglob("*") if p.is_file() and p.name != "bootstrap.min.css")


# --- TC-061 ------------------------------------------------------------------------------------


def _credential_files() -> list[Path]:
    files = list(_python_sources())
    files += sorted((SRC / "deploy").rglob("*.sh"))
    files += [ROOT / "compose.yaml", ROOT / "Dockerfile"]
    return [p for p in files if p.is_file()]


@pytest.mark.tc("TC-061")
def test_no_account_or_default_credential_is_seeded() -> None:
    """The scan and its two exclusions are in credential_scan.py; the stack test runs the same
    scan inside the built image."""
    found: list[str] = []
    for path in _credential_files():
        found += credential_scan.problems(
            path.relative_to(ROOT).as_posix(), path.read_text("utf-8")
        )
    migrations = [p for p in _python_sources() if "migrations" in p.parts]
    root_migrations = ROOT / "migrations"
    if root_migrations.is_dir():
        migrations += sorted(root_migrations.rglob("*.py"))
    assert migrations, "no migration found: the scan would prove nothing"
    for path in migrations:
        found += credential_scan.problems(
            path.relative_to(ROOT).as_posix(), path.read_text("utf-8")
        )
    problems = sorted(set(found))
    fixtures = [
        p
        for p in [*SRC.rglob("*.json"), *SRC.rglob("*.yaml"), *SRC.rglob("*.yml")]
        if "staticfiles" not in p.parts
        and re.search(r"accounts\.user|user_account", p.read_text("utf-8"))
    ]
    problems += [f"{p.relative_to(ROOT)}: a fixture holding accounts" for p in fixtures]
    assert problems == []
    # The two runtime places exist, so the exclusion is real and the scan checks them.
    for suffix in credential_scan.ALLOWED_RUNTIME_CREATION:
        assert (SRC / suffix).is_file(), suffix


def test_the_credential_scan_catches_what_it_is_meant_to_catch() -> None:
    for sample in (
        'DB_PASSWORD = "hunter2x"',
        "admin/admin",
        "ADMIN_SECRET: 'abcd1234'",
        "default_pwd='letmein'",
    ):
        assert credential_scan.DEFAULT_CREDENTIAL.search(sample), sample
    assert not credential_scan.DEFAULT_CREDENTIAL.search('password = os.environ["X"]')
    assert not credential_scan.DEFAULT_CREDENTIAL.search("password_field = forms.CharField()")
    for sample in (
        "INSERT INTO `user_account` (login_name) VALUES ('admin')",
        "call_command('loaddata', 'x')",
        "call_command('createsuperuser')",
    ):
        assert credential_scan.SEEDED_DATA.search(sample), sample
    # An ORM create is refused everywhere except the two runtime places, and there only with a
    # generated temporary password and a forced change.
    create = "User.objects.create(login_name='a', password='x')"
    assert credential_scan.problems("src/items/service.py", create)
    assert credential_scan.problems("src/accounts/migrations/0009_seed.py", create)
    runtime = "src/usermgmt/views.py"
    assert credential_scan.problems(runtime, create)  # fixed password, no forced change
    good = "pw = generate_temp_password()\nUser.objects.create(must_change_password=True)"
    assert credential_scan.problems(runtime, good) == []
    assert credential_scan.problems("src/accounts/migrations/0009.py", good)  # never in a migration


# --- TC-088 ------------------------------------------------------------------------------------

INLINE_STYLE = re.compile(r"(?i)<style\b|\bstyle\s*=")
BOOTSTRAP_DATA_ATTRIBUTE = re.compile(r"(?i)\bdata-bs-")


def _inline_style_hits(text: str) -> list[str]:
    return [m.group(0) for m in INLINE_STYLE.finditer(text)]


@pytest.mark.tc("TC-088")
def test_no_template_or_own_static_file_has_inline_style_or_bootstrap_data_attributes() -> None:
    templates = _templates()
    assert len(templates) >= 20, "the template scan found too few files"
    problems: list[str] = []
    for path in templates:
        text = path.read_text("utf-8")
        for hit in _inline_style_hits(text):
            problems.append(f"{path.relative_to(ROOT)}: {hit!r}")
        if BOOTSTRAP_DATA_ATTRIBUTE.search(text):
            problems.append(f"{path.relative_to(ROOT)}: data-bs- attribute")
    for path in _project_static_files():
        if path.suffix in {".svg", ".css", ".html", ".js"} and path.name != "htmx.min.js":
            for hit in _inline_style_hits(path.read_text("utf-8")):
                if path.suffix == ".svg" or hit.lower().startswith("<style"):
                    problems.append(f"{path.relative_to(ROOT)}: {hit!r}")
    for path in sorted((SRC / "static_client" / "static").rglob("*.svg")):
        assert "<script" not in path.read_text("utf-8").lower(), path
    assert problems == []


def test_the_inline_style_scan_catches_what_it_is_meant_to_catch() -> None:
    assert _inline_style_hits('<p style="color:red">x</p>')
    assert _inline_style_hits("<STYLE>p{}</STYLE>")
    assert not _inline_style_hits('<p class="lifestyle">x</p>')
    assert BOOTSTRAP_DATA_ATTRIBUTE.search('<button data-bs-toggle="collapse">')


def _rules(css: str) -> list[tuple[list[str], str]]:
    """The innermost ``selector { body }`` blocks of a stylesheet (at-rule wrappers are skipped)."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return [
        ([s.strip() for s in m.group(1).split(",")], m.group(2))
        for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css)
    ]


def _used_classes() -> set[str]:
    words: set[str] = set()
    for path in _templates():
        for value in re.findall(r'class="([^"]*)"', path.read_text("utf-8")):
            words.update(re.findall(r"[A-Za-z_][\w-]*", value))
    return words


def _selector_is_used(selector: str, used: set[str]) -> bool:
    if "data-bs-theme" in selector:  # the dark theme is never switched on
        return False
    return set(re.findall(r"\.([A-Za-z_][\w-]*)", selector)) <= used


def _data_url_rules_in_use(css: str, used: set[str]) -> list[tuple[str, str]]:
    """``(selector, name)`` of each ``data:`` image that a class used by a template reaches.

    A custom property that holds a ``data:`` URL counts when a used rule reads it with ``var()``.
    A ``data:`` URL written straight into a property counts when its own rule is used.
    """
    rules = _rules(css)
    found: list[tuple[str, str]] = []
    for selectors, body in rules:
        if "data:" not in body:
            continue
        used_selectors = [s for s in selectors if _selector_is_used(s, used)]
        if not used_selectors:
            continue
        properties = re.findall(r"(--[\w-]+)\s*:\s*url\(\s*[\"']?data:", body)
        for name in properties:
            consumers = [
                s
                for sels, other in rules
                if f"var({name}" in other
                for s in sels
                if _selector_is_used(s, used)
            ]
            if consumers:
                found.append((used_selectors[0], name))
        stripped = re.sub(r"--[\w-]+\s*:\s*url\(\s*[\"']?data:[^)]*\)", "", body)
        if "data:" in stripped:
            found.append((used_selectors[0], "background-image"))
    return found


def _is_overridden(app_css: str, selector: str, name: str) -> bool:
    for selectors, body in _rules(app_css):
        if name.startswith("--"):
            if re.search(rf"{re.escape(name)}\s*:\s*url\(\s*[\"']?(?!data:)", body):
                return True
        elif selector in selectors and re.search(
            r"background(-image)?\s*:[^;]*url\(\s*[\"']?(?!data:)", body
        ):
            return True
    return False


@pytest.mark.tc("TC-088")
def test_every_bootstrap_data_image_that_a_used_class_reaches_is_overridden_in_app_css() -> None:
    """SEC-034, ux-design 'Bootstrap built-in data: images replaced by local files'."""
    static = SRC / "static_client" / "static" / "css"
    bootstrap = (static / "bootstrap.min.css").read_text("utf-8")
    app = (static / "app.css").read_text("utf-8")
    assert "data:" not in app, "app.css must not hold a data: URL itself"
    used = _used_classes()
    assert {"form-select", "btn", "navbar"} <= used, "the used-class scan found too little"
    in_use = _data_url_rules_in_use(bootstrap, used)
    assert in_use, "the scan found no data: image in use: it cannot be right for Bootstrap 5.3.9"
    not_overridden = [(s, n) for s, n in in_use if not _is_overridden(app, s, n)]
    assert not_overridden == []


def test_the_data_url_scan_follows_used_classes_and_overrides() -> None:
    css = (
        '.a{--bs-x:url("data:image/svg+xml,AA")}.a{background-image:var(--bs-x)}'
        '.unused{--bs-y:url("data:image/svg+xml,BB")}.unused-use{background-image:var(--bs-y)}'
        '[data-bs-theme=dark] .a{--bs-x:url("data:image/svg+xml,CC")}'
        '.direct{background-image:url("data:image/svg+xml,DD")}'
    )
    used = {"a", "direct"}
    assert _data_url_rules_in_use(css, used) == [(".a", "--bs-x"), (".direct", "background-image")]
    assert _is_overridden(".a{--bs-x:url(/static/x.svg)}", ".a", "--bs-x")
    assert not _is_overridden(".a{color:red}", ".a", "--bs-x")
    direct = ".direct{background-image:url(/static/d.svg)}"
    assert _is_overridden(direct, ".direct", "background-image")


# --- TC-089 ------------------------------------------------------------------------------------

GOOD_SBOM = (
    "htmx.org",
    "sortablejs",
    "segno",
    "static/css/bootstrap.min.css",
    "lucide",
    "static/img/mascot-ok.svg",
)
VARIANTS = [
    ("the Lucide SVG files", [n for n in GOOD_SBOM if n != "lucide"], True),
    ("LICENSE-lucide", list(GOOD_SBOM), False),
    ("Bootstrap JavaScript", [*GOOD_SBOM, "static/js/bootstrap.bundle.min.js"], True),
    ("HTMX", [n for n in GOOD_SBOM if n != "htmx.org"], True),
    ("the mascot SVG files", [n for n in GOOD_SBOM if n != "static/img/mascot-ok.svg"], True),
    ("segno", [n for n in GOOD_SBOM if n != "segno"], True),
]


def _write_sbom(path: Path, names: list[str]) -> Path:
    path.write_text(
        json.dumps({"components": [{"name": n, "type": "file"} for n in names]}), encoding="utf-8"
    )
    return path


def _run_sbom(
    tmp_path: Path, names: list[str], licence: bool, capsys: pytest.CaptureFixture[str]
) -> tuple[int, str]:
    static = tmp_path / "static"
    static.mkdir()
    if licence:
        (static / "LICENSE-lucide").write_text("ISC", encoding="utf-8")
    sbom = _write_sbom(tmp_path / "sbom.json", names)
    code = vr.main(["x", "sbom", "--sbom", str(sbom), "--static-dir", str(static)], lambda ref: ref)
    return code, capsys.readouterr().out


@pytest.mark.tc("TC-089")
def test_a_good_sbom_passes_and_each_of_the_six_bad_variants_fails_naming_the_item(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    good_dir = tmp_path / "good"
    good_dir.mkdir()
    code, out = _run_sbom(good_dir, list(GOOD_SBOM), True, capsys)
    assert (code, out.strip()) == (0, "OK")
    for number, (item, names, licence) in enumerate(VARIANTS):
        work = tmp_path / f"variant{number}"
        work.mkdir()
        code, out = _run_sbom(work, names, licence, capsys)
        assert code != 0, item
        assert out.startswith("FAIL:") and item in out, (item, out)
    assert len(VARIANTS) == 6


# --- TC-165 ------------------------------------------------------------------------------------

ACCOUNT_COLUMNS = {
    "id",
    "login_name",
    "display_name",
    "role",
    "is_enabled",
    "must_change_password",
    "temp_password_expires_at",
    "password_hash",
    "failed_login_count",
    "locked_until",
    "totp_secret_enc",
    "totp_pending_enc",
    "last_totp_step",
    "anonymised",
    "created_at",
    "updated_at",
}
CONTACT_WORDS = re.compile(r"(?i)mail|phone|mobile|tel\b|address|street|city|zip|postal|birth")
FORM_FIELDS = {
    "login_name",
    "display_name",
    "role",
    "password",
    "current_password",
    "new_password",
    "new_password2",
    "code",
    "confirmation",
    "form_token",
    "confirm_token",
    "next",
    "step",
    "version",
}


@pytest.mark.tc("TC-165")
def test_the_account_model_and_every_user_form_hold_no_contact_data() -> None:
    from django.forms import Form

    from accounts import forms as account_forms
    from accounts.models import User
    from usermgmt import forms as user_forms

    columns = {field.column for field in User._meta.concrete_fields}
    assert columns == ACCOUNT_COLUMNS
    assert [c for c in columns if CONTACT_WORDS.search(c)] == []

    seen = 0
    for module in (account_forms, user_forms):
        for value in vars(module).values():
            if isinstance(value, type) and issubclass(value, Form) and value is not Form:
                seen += 1
                names = set(value.base_fields)
                assert names <= FORM_FIELDS, (value.__name__, names - FORM_FIELDS)
                assert [n for n in names if CONTACT_WORDS.search(n)] == []
    assert seen >= 4


@pytest.mark.tc("TC-165")
@pytest.mark.db
@pytest.mark.django_db
def test_the_account_table_in_the_database_holds_no_contact_columns() -> None:
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute("SHOW COLUMNS FROM user_account")
        columns = {row[0] for row in cursor.fetchall()}
    assert columns == ACCOUNT_COLUMNS


# --- TC-309 ------------------------------------------------------------------------------------

MODEL_NAMES = ("ActionToken", "UploadAttempt")
WRITE_METHODS = {"update", "save", "bulk_update", "update_or_create"}
RAW_UPDATE = re.compile(r"(?is)\bupdate\b[^;\"']{0,120}?\b(action_token|upload_attempt)\b")


def _orm_update_calls(source: str) -> list[str]:
    """Calls of an update-like method on ``ActionToken`` or ``UploadAttempt`` or on a name bound
    to an expression that mentions one of them."""
    tree = ast.parse(source)
    bound: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(m in ast.unparse(node.value) for m in MODEL_NAMES):
            bound.update(t.id for t in node.targets if isinstance(t, ast.Name))
    hits: list[str] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in WRITE_METHODS
        ):
            receiver = ast.unparse(node.func.value)
            root = receiver.split(".")[0].split("(")[0]
            if any(m in receiver for m in MODEL_NAMES) or root in bound:
                hits.append(ast.unparse(node))
    return hits


@pytest.mark.tc("TC-309")
def test_no_code_updates_an_action_token_or_an_upload_attempt() -> None:
    sources = list(_python_sources())
    assert len(sources) > 100, "the source scan found too few files"
    problems: list[str] = []
    for path in sources:
        text = path.read_text("utf-8")
        if RAW_UPDATE.search(text):
            problems.append(f"{path.relative_to(ROOT)}: an UPDATE statement")
        problems += [f"{path.relative_to(ROOT)}: {hit}" for hit in _orm_update_calls(text)]
    assert problems == []


def test_the_update_scan_catches_what_it_is_meant_to_catch() -> None:
    assert RAW_UPDATE.search("cursor.execute('UPDATE `tracker_ops`.`action_token` SET x = 1')")
    assert RAW_UPDATE.search('"update upload_attempt set attempted_at = now()"')
    assert not RAW_UPDATE.search("DELETE FROM `tracker_ops`.`action_token` WHERE token_hash = %s")
    assert _orm_update_calls("ActionToken.objects.filter(pk=1).update(purpose='x')")
    assert _orm_update_calls("t = ActionToken.objects.get(pk=1)\nt.purpose = 'x'\nt.save()")
    assert _orm_update_calls("UploadAttempt.objects.bulk_update([], ['user_id'])")
    assert not _orm_update_calls("ActionToken.objects.filter(pk=1).delete()")
    assert not _orm_update_calls("Item.objects.filter(pk=1).update(updated_at=now)")


# --- TC-061, the part that needs the database ---------------------------------------------------


@pytest.mark.tc("TC-061")
@pytest.mark.db
@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("clean_ops_tables")
@pytest.mark.urls("urls_accounts")
def test_default_logins_are_refused_on_a_database_with_no_account() -> None:
    from accounts.models import User
    from accounts_support import new_client, text

    assert User.objects.count() == 0
    for login_name, password in (("admin", "admin"), ("admin", "password"), ("admin", "")):
        response = new_client().post("/login", {"login_name": login_name, "password": password})
        assert response.status_code == 200, (login_name, password)
        assert text("msg.login_failed") in response.content.decode()
    from sessions_app.models import Session

    assert not Session.objects.filter(user_id__isnull=False).exists()


# --- TC-185 ------------------------------------------------------------------------------------


def _compose_services() -> dict[str, dict[str, object]]:
    import yaml

    data = yaml.safe_load((ROOT / "compose.yaml").read_text("utf-8"))
    services: dict[str, dict[str, object]] = data["services"]
    return services


@pytest.mark.tc("TC-185")
def test_the_compose_file_passes_every_clause_of_the_lint_rules() -> None:
    """The clauses of TC-185, read with ADR-007 and ADR-011: ``volinit`` is the one-shot job that
    sets owner and mode of the volumes (root, CHOWN and FOWNER only, no network), and the secret
    ``db_migrate_password`` is also mounted in ``db``, whose init creates the migrate account."""
    import yaml

    services = _compose_services()
    top = yaml.safe_load((ROOT / "compose.yaml").read_text("utf-8"))
    assert len(services) == 8

    for name, service in services.items():
        assert service["cap_drop"] == ["ALL"], name
        assert service["security_opt"] == ["no-new-privileges:true"], name
        assert service["read_only"] is True, name
        assert service["pull_policy"] == "never", name
        assert not service.get("privileged"), name
        user = str(service["user"]).split(":")[0]
        if name == "volinit":
            assert service["cap_add"] == ["CHOWN", "FOWNER"] and service["network_mode"] == "none"
        else:
            assert user.isdigit() and int(user) >= 999, (name, service["user"])
    assert vr.check_compose({"services": services}) == []  # the release script's own rule

    # db: no ports, the internal network only.
    assert "ports" not in services["db"]
    assert (
        services["db"]["networks"] == ["backend"] and top["networks"]["backend"]["internal"] is True
    )
    # The worker has no network; only the app and the proxy reach a network with a route out.
    assert services["imgworker"]["network_mode"] == "none"
    assert "internal" not in top["networks"]["edge"]
    routed = {
        name for name, service in services.items() if "edge" in (service.get("networks") or [])
    }
    assert routed == {"app", "proxy"}
    assert {name for name, s in services.items() if "ports" in s} == {"proxy"}

    mounting_migrate = {
        name for name, s in services.items() if "db_migrate_password" in (s.get("secrets") or [])
    }
    assert mounting_migrate == {"migrate", "db"}
    tls_volume = {
        name
        for name, s in services.items()
        if any(str(v).startswith("caddy_data:") for v in (s.get("volumes") or []))
    }
    assert tls_volume == {"proxy", "volinit"}
    proxy = services["proxy"]
    assert not proxy.get("secrets")
    environment = proxy.get("environment") or {}
    assert not [k for k in environment if re.search(r"(?i)password|secret|key", str(k))]
    assert not [v for v in proxy.get("volumes") or [] if "secret" in str(v).lower()]


# --- TC-182 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-182")
def test_the_deploy_check_passes_at_warning_level() -> None:
    from django.core.management import call_command

    call_command("check", deploy=True, fail_level="WARNING")


# --- TC-085 ------------------------------------------------------------------------------------

QUERY_METHODS = {"execute", "executemany", "raw", "extra"}


def _built_from_strings(expression: ast.expr, assigned: dict[str, list[ast.expr]]) -> bool:
    """True for an f-string with values, ``a + b``, ``"..." % x`` or ``"...".format(...)``."""
    if isinstance(expression, ast.JoinedStr):
        return any(isinstance(part, ast.FormattedValue) for part in expression.values)
    if isinstance(expression, ast.BinOp) and isinstance(expression.op, ast.Add | ast.Mod):
        return True
    if (
        isinstance(expression, ast.Call)
        and isinstance(expression.func, ast.Attribute)
        and expression.func.attr == "format"
    ):
        return True
    if isinstance(expression, ast.Name):
        return any(_built_from_strings(value, {}) for value in assigned.get(expression.id, []))
    return False


def _string_built_queries(source: str) -> list[str]:
    tree = ast.parse(source)
    assigned: dict[str, list[ast.expr]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assigned.setdefault(target.id, []).append(node.value)
    hits = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in QUERY_METHODS
            and node.args
            and _built_from_strings(node.args[0], assigned)
        ):
            hits.append(ast.unparse(node)[:80])
    return hits


@pytest.mark.tc("TC-085")
def test_no_query_in_the_source_is_built_from_strings() -> None:
    problems = []
    for path in _python_sources():
        for hit in _string_built_queries(path.read_text("utf-8")):
            problems.append(f"{path.relative_to(ROOT)}: {hit}")
    assert problems == []


def test_the_string_built_query_scan_catches_what_it_is_meant_to_catch() -> None:
    assert _string_built_queries('cursor.execute(f"SELECT * FROM t WHERE a = {x}")')
    assert _string_built_queries('cursor.execute("SELECT * FROM t WHERE a = %s" % x)')
    assert _string_built_queries('sql = "SELECT " + name\ncursor.execute(sql)')
    assert _string_built_queries('Item.objects.raw("SELECT * FROM t WHERE a = {}".format(x))')
    assert not _string_built_queries('cursor.execute("SELECT 1 WHERE a = %s", [x])')
    assert not _string_built_queries("cursor.execute(_CONSUME_SQL, [x])")
