"""Project-wide guard for SEC-032 (SR-004): no template or Python file marks text as safe HTML.

The design bans ``|safe``, ``mark_safe``, ``{% autoescape off %}``, ``SafeString`` and
``format_html`` (THR-014, ASVS V5.3.3). This test walks every template and Python file under
``src/`` and fails on any of them. It needs no database. There is no exclusion: the code has no
need for any of them, and Django's own code lives outside ``src/``. Python files are read with
``ast``, so a name in a comment or in a docstring (for example a note that ``|safe`` is banned)
does not count, while a call, an import, an attribute or a string constant that is not a
docstring does.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
TEMPLATE_SUFFIXES = {".html", ".htm", ".txt", ".xml", ".svg", ".djhtml", ".jinja", ".jinja2"}
FORBIDDEN_NAMES = {
    "mark_safe",
    "SafeString",
    "SafeText",
    "SafeData",
    "format_html",
    "format_html_join",
}
TEMPLATE_PATTERNS = (
    re.compile(r"\|\s*safe"),  # |safe and |safeseq
    re.compile(r"\{%-?\s*autoescape\s+off", re.IGNORECASE),
    re.compile(r"mark_safe|SafeString|SafeText|format_html"),
)


def _template_findings(text: str) -> list[str]:
    return [p.pattern for p in TEMPLATE_PATTERNS if p.search(text)]


def _docstring_nodes(tree: ast.AST) -> set[int]:
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = node.body
            first = body[0] if body else None
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                found.add(id(first.value))
    return found


def _python_findings(source: str) -> list[str]:
    tree = ast.parse(source)
    docstrings = _docstring_nodes(tree)
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            found.append(node.id)
        elif isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_NAMES:
            found.append(node.attr)
        elif isinstance(node, ast.alias) and node.name.split(".")[-1] in FORBIDDEN_NAMES:
            found.append(node.name)
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
        ):
            found.extend(_template_findings(node.value))  # a template written in a string
    return found


def _files() -> tuple[list[Path], list[Path]]:
    templates, code = [], []
    for path in sorted(SRC.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        if path.suffix == ".py":
            code.append(path)
        elif path.suffix in TEMPLATE_SUFFIXES:
            templates.append(path)
    return templates, code


def test_no_template_uses_safe_or_turns_autoescape_off() -> None:
    templates, _ = _files()
    assert len(templates) > 20, "the walk found the templates"
    bad = {
        str(path.relative_to(SRC)): found
        for path in templates
        if (found := _template_findings(path.read_text(encoding="utf-8")))
    }
    assert bad == {}


def test_no_python_file_uses_mark_safe_safestring_or_format_html() -> None:
    _, code = _files()
    assert len(code) > 100, "the walk found the code"
    bad = {
        str(path.relative_to(SRC)): found
        for path in code
        if (found := _python_findings(path.read_text(encoding="utf-8")))
    }
    assert bad == {}


def test_the_guard_itself_catches_each_forbidden_form() -> None:
    for sample in (
        "{{ value|safe }}",
        "{{ value | safe }}",
        "{{ values|safeseq }}",
        "{% autoescape off %}x{% endautoescape %}",
        "{%autoescape off%}",
    ):
        assert _template_findings(sample), sample
    assert not _template_findings("{{ value }} {% autoescape on %}")
    for code in (
        "from django.utils.safestring import mark_safe\n",
        "import django.utils.html as h\nh.format_html('<b>{}</b>', 1)\n",
        "from django.utils.safestring import SafeString\nx = SafeString('a')\n",
        "x = mark_safe('a')\n",
        "T = '{{ a|safe }}'\n",
    ):
        assert _python_findings(code), code
    assert not _python_findings('"""A note that |safe and mark_safe are banned."""\nx = 1\n')
    assert not _python_findings("# mark_safe is banned\nx = 1\n")
