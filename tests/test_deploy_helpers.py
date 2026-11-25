"""Tests of the small container helpers: health probes, process check, lock file tool (MOD-015).

Extra tests that map to no TC. The probes run against a server on the loopback address of the test
machine; no network beyond it is used.
"""

from __future__ import annotations

import http.server
import threading
from collections.abc import Iterator
from http import HTTPStatus
from pathlib import Path

import pytest

from deploy import healthcheck, make_lock, proccheck


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - the name the server calls
        body = b"ok" if self.path == "/healthz" else b"nope"
        self.send_response(HTTPStatus.OK if self.path == "/healthz" else HTTPStatus.NOT_FOUND)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


@pytest.fixture
def server() -> Iterator[int]:
    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield int(httpd.server_address[1])
    httpd.shutdown()
    httpd.server_close()


def test_the_http_probe_wants_200_and_the_body_ok(server: int) -> None:
    assert healthcheck.http_ok(f"http://127.0.0.1:{server}/healthz") is True
    assert healthcheck.http_ok(f"http://127.0.0.1:{server}/other") is False
    assert healthcheck.main(["x", "http", f"http://127.0.0.1:{server}/healthz"]) == 0
    assert healthcheck.main(["x", "http", f"http://127.0.0.1:{server}/other"]) == 1


def test_the_http_probe_refuses_any_address_but_the_loopback_one() -> None:
    with pytest.raises(ValueError, match="loopback"):
        healthcheck.http_ok("http://203.0.113.9/healthz")
    with pytest.raises(ValueError, match="loopback"):
        healthcheck.http_ok("https://127.0.0.1/healthz")


def test_a_dead_port_is_not_ready_and_a_listening_one_is(server: int) -> None:
    assert healthcheck.tcp_ready("127.0.0.1", server, 0.0) is True
    assert healthcheck.main(["x", "tcp", "127.0.0.1", str(server)]) == 0
    closed = healthcheck.tcp_ready("127.0.0.1", 1, 0.0)
    assert closed is False
    assert healthcheck.main(["x", "bogus"]) == 2


def test_the_process_check_finds_a_command_name_in_a_proc_tree(tmp_path: Path) -> None:
    for pid, name in (("1", "tini"), ("7", "supercronic")):
        (tmp_path / pid).mkdir()
        (tmp_path / pid / "comm").write_text(name + "\n", encoding="utf-8")
    (tmp_path / "self").mkdir()
    assert proccheck.running("supercronic", tmp_path) is True
    assert proccheck.running("gunicorn", tmp_path) is False
    assert proccheck.main(["x"]) == 2


def test_the_lock_tool_reads_only_exact_pins_and_applies_markers_for_linux() -> None:
    text = 'Django==5.2.19\ntzdata==2026.6 ; sys_platform == "win32"\n# comment\n\npyotp==2.12.1\n'
    assert make_lock.read_pins(text) == [("Django", "5.2.19"), ("pyotp", "2.12.1")]
    with pytest.raises(ValueError, match="not an exact pin"):
        make_lock.read_pins("Django>=5\n")


def test_the_lock_tool_keeps_the_files_a_linux_amd64_python_313_image_can_use() -> None:
    wanted = make_lock.wanted
    assert wanted("Django-5.2.19.tar.gz")
    assert wanted("Django-5.2.19-py3-none-any.whl")
    assert wanted("cryptography-50.0.2-cp311-abi3-manylinux_2_28_x86_64.whl")
    assert wanted("Pillow-13.0.0-cp313-cp313-manylinux_2_28_x86_64.whl")
    assert wanted("cffi-2.1.1-cp313-cp313-musllinux_1_2_x86_64.whl")
    assert not wanted("Pillow-13.0.0-cp313-cp313-win_amd64.whl")
    assert not wanted("Pillow-13.0.0-cp312-cp312-manylinux_2_28_x86_64.whl")
    assert not wanted("Pillow-13.0.0-cp313-cp313t-manylinux_2_28_x86_64.whl")
    assert not wanted("cffi-2.1.1-cp313-cp313-manylinux_2_28_aarch64.whl")
    assert not wanted("cffi-2.1.1-cp313-cp313-macosx_11_0_arm64.whl")
