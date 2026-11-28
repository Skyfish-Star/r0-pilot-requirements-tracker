"""Phase 5 security tests of attachments and the image worker (batch 3).

TC-072, TC-079, TC-134, TC-135, TC-140, TC-141 (the worker cases), TC-142, TC-147, TC-149,
TC-221 to TC-225, TC-317, TC-320 and TC-321. The upload route is attacked the way a user or a
compromised worker would: a file whose name lies about its type, a body over the limit, a
request without a session, another item's attachment ID, a worker that answers wrongly.

The quota and rights tests use the worker stub (the real decoder is not needed). The limit tests
(TC-141, TC-221, TC-222, TC-317) run the real worker server as a separate process, as in the
container, with test jobs from ``imgworker_hooks.py`` (hold, memory, CPU, wall clock); they need
fork, rlimits and Unix sockets, so they run on the Linux CI runner and are skipped elsewhere.
Concurrency is made deterministic with the child count of the worker and events, not with
sleeps. They need MariaDB (CD-01) and are deselected locally with ``-m "not db"``.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connections
from django.test import Client
from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart
from PIL import Image

from accounts.models import User
from accounts_support import make_user, new_client, shared_password, signed_in_client
from admin_support import make_admin
from attachments import imgclient, quota
from attachments.models import Attachment, UploadAttempt
from attachments_support import (
    Background,
    CountingPayload,
    WorkerStub,
    add_attachments,
    files_under,
    image_bytes,
    padded,
    png,
    stored,
    upload,
)
from audit.models import AuditLog
from imgworker.ping import ping
from items_support import ensure_levels, make_item
from tracker.messages import TEXT

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
    pytest.mark.urls("urls_accounts"),
]

linux_only = pytest.mark.skipif(
    sys.platform == "win32", reason="fork, rlimits and Unix sockets exist on Linux only"
)

TYPE = TEXT["msg.upload_type"]
COUNT = TEXT["msg.upload_count"]
SIZE = TEXT["msg.upload_size"]
QUOTA = TEXT["msg.upload_quota"]
DOWN = TEXT["msg.upload_down"]
TOO_MANY = TEXT["msg.too_many"]
HOOKS = Path(__file__).with_name("imgworker_hooks.py")
SRC = Path(__file__).resolve().parent.parent / "src"
GIF_NAME = re.compile(
    r"^[0-9a-f]{2}/[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}\.gif$"
)
FAKE_PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 32  # what the ``hold`` test job answers


@pytest.fixture(autouse=True)
def priority_levels(transactional_db: None) -> None:
    ensure_levels()


@pytest.fixture(autouse=True)
def volume(settings: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path / "attachments"
    (root / "incoming").mkdir(parents=True)
    locks = tmp_path / "locks"
    locks.mkdir()
    settings.TRACKER_ATTACHMENT_ROOT = str(root)
    settings.TRACKER_UPLOAD_LOCK_DIR = str(locks)
    settings.TRACKER_SLOT_DIR = str(locks)
    settings.TRACKER_IMGWORKER_SOCKET = str(tmp_path / "absent.sock")
    monkeypatch.setattr(quota, "free_bytes", lambda: 50_000_000_000)
    yield root


@pytest.fixture
def worker(monkeypatch: pytest.MonkeyPatch) -> WorkerStub:
    stub = WorkerStub()
    monkeypatch.setattr(imgclient, "process", stub)
    return stub


def client_for(user: User, **kwargs: Any) -> Client:
    return signed_in_client(user, raise_request_exception=False, **kwargs)


def reporter(prefix: str = "rep") -> User:
    return make_user("Reporter", prefix=prefix)


def triager(prefix: str = "tri") -> User:
    return make_user("Triager", prefix=prefix)


def body_of(response: Any) -> str:
    return str(response.content.decode())


def nothing_stored(volume: Path, files_before: list[str] | None = None) -> bool:
    return files_under(volume) == (files_before or [])


# --- the real worker as a separate process (Linux) -----------------------------------------------


class RealWorker:
    def __init__(self, path: str, process: subprocess.Popen[bytes]) -> None:
        self.path = path
        self.process = process

    def children(self) -> int:
        """How many processes have the worker as their parent (read from /proc)."""
        found = 0
        for entry in os.listdir("/proc"):
            if entry.isdigit():
                try:
                    stat = Path(f"/proc/{entry}/stat").read_text()
                except OSError:
                    continue
                if int(stat.rsplit(")", 1)[1].split()[1]) == self.process.pid:
                    found += 1
        return found

    def wait_for_children(self, count: int, timeout: float = 20.0) -> None:
        deadline = time.monotonic() + timeout
        while self.children() < count:
            assert time.monotonic() < deadline, f"the worker never ran {count} jobs"
            time.sleep(0.02)


@pytest.fixture
def start_worker() -> Iterator[Any]:
    directory = tempfile.mkdtemp(prefix="imgu")  # a short path: Unix socket paths are limited
    started: list[RealWorker] = []

    def run(mode: str, job_timeout: float = 10.0) -> RealWorker:
        path = os.path.join(directory, f"{mode}.sock")
        env = {**os.environ, "PYTHONPATH": str(SRC), "PYTHONDONTWRITEBYTECODE": "1"}
        process = subprocess.Popen(  # fixed argv built by the test, no shell
            [sys.executable, str(HOOKS), path, mode, "50", str(job_timeout)], env=env
        )
        found = RealWorker(path, process)
        started.append(found)
        deadline = time.monotonic() + 30
        while not ping(path):
            assert process.poll() is None, "the worker process ended at start"
            assert time.monotonic() < deadline, "the worker did not answer its ping"
            time.sleep(0.1)
        return found

    yield run
    for found in started:
        found.process.kill()
        found.process.wait(10)
    shutil.rmtree(directory, ignore_errors=True)


def point_at(settings: Any, found: RealWorker) -> None:
    settings.TRACKER_IMGWORKER_SOCKET = found.path


# --- TC-072 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-072")
def test_30_uploads_in_an_hour_are_accepted_and_the_31st_is_429(
    worker: WorkerStub, volume: Path, clock: Any
) -> None:
    owner, tri, other = reporter("owner"), triager(), make_admin()
    items = [make_item(owner) for _ in range(31)]
    client = client_for(tri)
    accepted = [upload(client, items[n], png()).status_code for n in range(30)]
    assert accepted == [302] * 30
    assert Attachment.objects.count() == 30
    limited = upload(client, items[30], png())  # the 31st attempt in the hour
    assert limited.status_code == 429 and TOO_MANY in body_of(limited)
    assert limited["Retry-After"]
    assert Attachment.objects.count() == 30 and len(files_under(volume)) == 30
    # The allowance is per user: another account is not limited by it.
    assert upload(client_for(other), items[30], png()).status_code == 302
    clock.advance(hours=1, seconds=1)
    assert upload(client, items[30], png()).status_code == 302  # after the hour


# --- TC-079 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-079")
def test_attachment_routes_redirect_the_anonymous_and_404_the_rest() -> None:
    owner, adm = reporter("owner"), make_admin()
    item, other_item = make_item(owner), make_item(owner)
    attachment, payload = stored(item, owner)
    removed, _ = stored(item, owner)
    admin = client_for(adm)
    assert admin.post(f"/items/{item.pk}/attachments/{removed.pk}/remove").status_code == 302

    def routes(item_id: Any, att_id: Any) -> list[tuple[str, str]]:
        base = f"/items/{item_id}/attachments/{att_id}"
        return [("get", f"{base}/inline"), ("get", f"{base}/download"), ("post", f"{base}/remove")]

    def send(client: Client, item_id: Any, att_id: Any) -> list[Any]:
        return [getattr(client, method)(url) for method, url in routes(item_id, att_id)]

    # Step 1: no session.
    for response in send(new_client(raise_request_exception=False), item.pk, attachment.pk):
        assert response.status_code == 302 and response["Location"].startswith("/login")
        assert payload not in response.content
    # Steps 2 to 4: an Admin, with an unknown item, an unknown attachment, the attachment under
    # the wrong item, and the removed attachment: always 404, never 403, no file bytes.
    cases = [
        (999999, attachment.pk),
        (item.pk, 999999),
        (other_item.pk, attachment.pk),
        (item.pk, removed.pk),
    ]
    for item_id, att_id in cases:
        for response in send(admin, item_id, att_id):
            assert response.status_code == 404, (item_id, att_id)
            assert payload not in response.content
    assert Attachment.objects.get(pk=attachment.pk).removed_at is None  # step 3 did not remove it
    # Step 5: the control.
    ok = admin.get(f"/items/{item.pk}/attachments/{attachment.pk}/download")
    assert ok.status_code == 200 and ok.content == payload


# --- TC-134 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-134")
def test_html_svg_and_pdf_are_refused_and_a_gif_named_exe_is_stored_as_gif(
    worker: WorkerStub, volume: Path
) -> None:
    tri = triager()
    item = make_item(reporter())
    client = client_for(tri)
    refused = {
        "html named x.png": (
            b"<html><body><script>alert(1)</script></body></html>",
            "x.png",
            "image/png",
        ),
        "svg": (
            b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"></svg>',
            "a.svg",
            "image/svg+xml",
        ),
        "pdf": (
            b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n",
            "a.pdf",
            "application/pdf",
        ),
    }
    for label, (data, name, content_type) in refused.items():
        response = upload(client, item, data, name=name, content_type=content_type)
        assert response.status_code == 400 and TYPE in body_of(response), label
        assert Attachment.objects.count() == 0 and files_under(volume) == [], label

    gif = image_bytes("GIF")
    response = upload(client, item, gif, name="x.exe", content_type="application/x-msdownload")
    assert response.status_code == 302
    row = Attachment.objects.get()
    assert row.format_code == 4
    names = files_under(volume)
    assert len(names) == 1 and GIF_NAME.match(names[0]), names
    for kind in ("download", "inline"):
        delivered = client.get(f"/items/{item.pk}/attachments/{row.pk}/{kind}")
        assert delivered.status_code == 200 and delivered["Content-Type"] == "image/gif"
        assert "exe" not in delivered.get("Content-Disposition", "")


# --- TC-135 ------------------------------------------------------------------------------------


def _multipart(data: bytes) -> bytes:
    return bytes(
        encode_multipart(BOUNDARY, {"file": SimpleUploadedFile("a.png", data, "image/png")})
    )


@pytest.mark.tc("TC-135")
def test_the_size_limit_at_its_boundary_and_the_sixth_file(
    worker: WorkerStub, volume: Path
) -> None:
    tri = triager()
    item = make_item(reporter())
    client = client_for(tri)
    assert upload(client, item, padded(png(), 10_000_000)).status_code == 302
    assert Attachment.objects.count() == 1

    for size in (10_000_001, 11_000_000):  # one byte over, and the 11 MB body
        body = _multipart(padded(png(), size))
        payload = CountingPayload(body)
        refused = client.generic(
            "POST",
            f"/items/{item.pk}/attachments",
            body,
            content_type=MULTIPART_CONTENT,
            **{"wsgi.input": payload},
        )
        assert refused.status_code == 413 and SIZE in body_of(refused), size
        # The app stopped at the first chunk over the cap: it read about the cap, not the body.
        assert 10_000_000 < payload.read_bytes <= 10_000_001 + 1_000_000, size
        assert payload.read_bytes < len(body) or size == 10_000_001
        assert Attachment.objects.count() == 1 and len(files_under(volume)) == 1

    # An EMPTY Content-Length (CONTENT_LENGTH="") makes Django read no body at all, so this step
    # proves only that an empty body stores nothing. It does not test a missing Content-Length
    # header: a chunked body without one, through the proxy, is tried by the stack test
    # test_a_chunked_upload_without_a_content_length_is_411_at_any_size in
    # tests/test_security_stack.py (ST-008, VD-28).
    body = _multipart(padded(png(), 10_000_001))
    headerless = client.generic(
        "POST",
        f"/items/{item.pk}/attachments",
        body,
        content_type=MULTIPART_CONTENT,
        CONTENT_LENGTH="",
    )
    assert headerless.status_code in {400, 413}  # an empty body, not a missing header
    assert Attachment.objects.count() == 1 and len(files_under(volume)) == 1

    full = make_item(reporter("full"))
    add_attachments(full, tri, 5)
    sixth = upload(client, full, png())
    assert sixth.status_code == 400 and COUNT in body_of(sixth)
    assert Attachment.objects.filter(item_id=full.pk).count() == 5


@pytest.mark.tc("TC-135")
def test_a_chunked_upload_without_a_content_length_is_413_not_403_and_stores_nothing(
    worker: WorkerStub, volume: Path
) -> None:
    """VD-27, D-30, ST-008: the app's guard, defence in depth since VD-28 (the proxy answers 411
    first). An upload POST with ``Transfer-Encoding: chunked`` and no Content-Length that reaches
    the app, with the CSRF check on (and no token sent, as a body that Django cannot read gives),
    gets the guard's 413 with the size message, not the CSRF 403, for a signed-in user and for an
    anonymous visitor (the 413 replaces the redirect to the login; nothing is stored either way).
    No attachment row, no upload attempt, no file and no audit entry result."""
    tri = triager()
    item = make_item(reporter())
    path = f"/items/{item.pk}/attachments"
    audit_before = AuditLog.objects.count()
    visitors = {
        "signed in": client_for(tri, enforce_csrf_checks=True),
        "anonymous": new_client(enforce_csrf_checks=True, raise_request_exception=False),
    }
    for label, visitor in visitors.items():
        refused = visitor.generic(
            "POST",
            path,
            b"",
            content_type=MULTIPART_CONTENT,
            HTTP_TRANSFER_ENCODING="chunked",
        )
        assert refused.status_code == 413, (label, refused.status_code)
        assert SIZE in body_of(refused), label
        assert refused["Cache-Control"] == "no-store", label
        assert Attachment.objects.count() == 0 and UploadAttempt.objects.count() == 0, label
        assert nothing_stored(volume), label
        assert AuditLog.objects.count() == audit_before, label


# --- TC-140 ------------------------------------------------------------------------------------


@pytest.mark.tc("TC-140")
def test_delivery_needs_a_session_for_normal_and_htmx_requests_and_after_logout() -> None:
    owner = reporter("owner")
    viewer = reporter("viewer")
    item = make_item(owner)
    attachment, payload = stored(item, owner)
    base = f"/items/{item.pk}/attachments/{attachment.pk}"
    anonymous = new_client(raise_request_exception=False)
    for kind in ("inline", "download"):
        plain = anonymous.get(f"{base}/{kind}")
        assert plain.status_code == 302 and plain["Location"].startswith("/login")
        htmx = anonymous.get(f"{base}/{kind}", HTTP_HX_REQUEST="true")
        assert htmx.status_code == 401 and htmx["HX-Redirect"].startswith("/login")
        assert payload not in plain.content + htmx.content

    session = new_client(raise_request_exception=False)
    signed = session.post(
        "/login", {"login_name": viewer.login_name, "password": shared_password()}
    )
    assert signed.status_code == 302
    key = session.cookies["__Host-sessionid"].value
    assert session.get(f"{base}/download").content == payload  # the control
    assert session.post("/logout").status_code == 302
    replay = new_client(raise_request_exception=False)
    replay.cookies["__Host-sessionid"] = key
    for kind in ("inline", "download"):
        later = replay.get(f"{base}/{kind}")
        assert later.status_code == 302 and later["Location"].startswith("/login")
        assert payload not in later.content


# --- TC-141 (the worker cases) -----------------------------------------------------------------


def _animated_gif(frames: int) -> bytes:
    images = [Image.new("RGB", (4, 4), (n % 256, n // 256, 0)) for n in range(frames)]
    output = io.BytesIO()
    images[0].save(output, "GIF", save_all=True, append_images=images[1:], duration=40, loop=0)
    return output.getvalue()


@linux_only
@pytest.mark.tc("TC-141")
def test_decode_limits_with_the_real_worker(start_worker: Any, settings: Any) -> None:
    """25,000,000 pixels (RGBA, the largest allowed decode, so the memory limit of 448 MiB is
    exercised for real), 200 frames and a 9 s decode are accepted; one pixel more, a declared
    20,000 by 20,000 image, 201 frames and an 11 s decode are refused with 400."""
    real = start_worker("real")
    nine = start_worker("hold9")
    eleven = start_worker("hold11")
    tri = triager()
    item = make_item(reporter())
    client = client_for(tri)

    def attempt(found: RealWorker, data: bytes) -> Any:
        point_at(settings, found)
        return upload(client, item, data)

    def refused(response: Any) -> bool:
        return bool(response.status_code == 400 and TYPE in body_of(response))

    biggest = attempt(real, image_bytes("PNG", (5000, 5000), "RGBA"))
    assert biggest.status_code == 302
    assert attempt(real, _animated_gif(200)).status_code == 302
    assert refused(attempt(real, image_bytes("PNG", (25_000_001, 1), "1")))
    assert refused(attempt(real, image_bytes("PNG", (20_000, 20_000), "1")))
    assert refused(attempt(real, _animated_gif(201)))
    assert Attachment.objects.count() == 2

    # A decode of 9 s (inside the 10 s limit) is accepted; the list answers meanwhile.
    # The list is requested by another client while the upload runs and must answer in under
    # 500 ms (TC-141). Its client is made first, so only the request is timed.
    point_at(settings, nine)
    reader = client_for(tri)
    reader.get("/items/")  # a warm-up request, before the upload starts
    held = Background(lambda: upload(client_for(tri), item, png()))
    nine.wait_for_children(1)
    started = time.perf_counter()
    listing = reader.get("/items/")
    listed = time.perf_counter() - started
    assert listing.status_code == 200 and listed < 0.5, f"the list took {listed * 1000:.0f} ms"
    assert held.result().status_code == 302

    # A decode of 11 s is killed at the limit: 400 within 11 s (TC-141), the list meanwhile
    # again in under 500 ms.
    point_at(settings, eleven)
    watcher = client_for(tri)
    watcher.get("/items/")
    began = time.perf_counter()
    late_upload = Background(lambda: upload(client_for(tri), item, png()))
    eleven.wait_for_children(1)
    started = time.perf_counter()
    listing = watcher.get("/items/")
    listed = time.perf_counter() - started
    assert listing.status_code == 200 and listed < 0.5, f"the list took {listed * 1000:.0f} ms"
    late = late_upload.result()
    took = time.perf_counter() - began
    assert refused(late) and took < 11.0, f"the 11 s decode was answered after {took:.1f} s"
    assert Attachment.objects.count() == 3


# --- TC-142 ------------------------------------------------------------------------------------


def _frame(code: int, body: bytes, length: int | None = None) -> bytes:
    return struct.pack(">IB", len(body) if length is None else length, code) + body


class FakeWorker:
    """A worker on a Unix socket that reads one request, sends ``reply`` and notes whether the
    app closed the connection afterwards."""

    def __init__(self, path: str, reply: bytes | None, *, linger: bool = True) -> None:
        self._linger = linger
        self.app_closed: bool | None = None
        self.observed = threading.Event()  # set when the fake has seen what the app did
        self._server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._server.bind(path)
        self._server.listen(1)
        self._reply = reply
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        conn, _ = self._server.accept()
        conn.settimeout(10)
        try:
            header = b""
            while len(header) < 4:
                chunk = conn.recv(4 - len(header))
                if not chunk:
                    return
                header += chunk
            (length,) = struct.unpack(">I", header)
            remaining = length
            while remaining:
                chunk = conn.recv(remaining)
                if not chunk:
                    return
                remaining -= len(chunk)
            if self._reply is None:
                return  # nothing: the connection just closes
            conn.sendall(self._reply)
            if not self._linger:
                return  # the connection closes with nothing more
            try:
                # The app must close its end. EOF is a clean close; a reset is what a peer sees
                # when it closes a socket that still holds unread bytes (the body of a reply the
                # app refused after reading only its header). Both mean "closed by the app".
                self.app_closed = conn.recv(1) == b""
            except (ConnectionResetError, BrokenPipeError):
                self.app_closed = True
        except OSError:
            pass  # a timeout leaves app_closed as None: the app did not close
        finally:
            conn.close()
            self._server.close()
            self.observed.set()

    def join(self) -> None:
        self._thread.join(15)


@linux_only
@pytest.mark.tc("TC-142")
def test_a_misbehaving_worker_gives_503_and_stores_nothing(settings: Any, volume: Path) -> None:
    tri = triager()
    item = make_item(reporter())
    client = client_for(tri)
    good = png()
    cases = {
        "announced length over 12,000,000": _frame(1, b"", length=12_000_001),
        "wrong format code": _frame(99, good),
        "bytes with the wrong magic number": _frame(1, b"\x00" * 64),
        "announced length not equal to the bytes": _frame(1, good, length=len(good) + 50),
        "nothing": None,
    }
    directory = tempfile.mkdtemp(prefix="imgf")
    try:
        for label, reply in cases.items():
            path = os.path.join(directory, "w.sock")
            fake = FakeWorker(
                path, reply, linger=label != "announced length not equal to the bytes"
            )
            settings.TRACKER_IMGWORKER_SOCKET = path
            response = upload(client, item, good)
            fake.join()
            assert fake.observed.wait(15), f"the fake worker saw nothing in case {label!r}"
            assert response.status_code == 503 and DOWN in body_of(response), label
            assert Attachment.objects.count() == 0 and files_under(volume) == [], label
            if label in {
                "announced length over 12,000,000",
                "wrong format code",
                "bytes with the wrong magic number",
            }:
                assert fake.app_closed is True, label  # the app closed the connection
            if os.path.exists(path):
                os.unlink(path)
    finally:
        shutil.rmtree(directory, ignore_errors=True)


# --- TC-147 ------------------------------------------------------------------------------------

STATUSES = ("New", "In progress", "Ready for testing", "Completed")


def _may_upload(role: str, status: str) -> bool:
    """The attachment rights table (UD-10), written out independently of the policy module."""
    if role in ("triager", "admin"):
        return True
    if role == "reporter":
        return status == "New"
    if role == "assignee":
        return status != "Completed"
    return False  # an unrelated reporter


def _may_remove(role: str, status: str, own_upload: bool) -> bool:
    if role in ("triager", "admin"):
        return True
    return own_upload and _may_upload(role, status)


@pytest.mark.tc("TC-147")
def test_upload_and_remove_follow_the_rights_table(worker: WorkerStub) -> None:
    owner, asg, stranger = reporter("owner"), reporter("asg"), reporter("stranger")
    tri, adm = triager(), make_admin()
    users = {"reporter": owner, "assignee": asg, "stranger": stranger, "triager": tri, "admin": adm}
    wrong: list[str] = []
    for role, user in users.items():
        client = client_for(user)
        for status in STATUSES:
            item = make_item(owner, status=status, assignee=asg)
            expected = _may_upload(role, status)
            before = Attachment.objects.filter(item_id=item.pk).count()
            response = upload(client, item, png())
            rows = Attachment.objects.filter(item_id=item.pk).count() - before
            if (response.status_code, rows) != ((302, 1) if expected else (403, 0)):
                wrong.append(f"upload {role} {status}: {response.status_code}, {rows} rows")
            for own in (True, False):
                holder = make_item(owner, status=status, assignee=asg)
                attachment, _ = stored(holder, user if own else tri)
                allowed = _may_remove(role, status, own)
                answer = client.post(f"/items/{holder.pk}/attachments/{attachment.pk}/remove")
                removed = Attachment.objects.get(pk=attachment.pk).removed_at is not None
                if (answer.status_code, removed) != ((302, True) if allowed else (403, False)):
                    wrong.append(f"remove {role} {status} own={own}: {answer.status_code}")
    assert wrong == []


# --- TC-149, TC-223, TC-224, TC-225, TC-320, TC-321 --------------------------------------------


@pytest.mark.tc("TC-149", "TC-223", "TC-224", "TC-225", "TC-320", "TC-321")
def test_quota_and_free_space_boundaries(
    worker: WorkerStub, volume: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Decimal bytes: the quota is 12,000,000,000 and the free-space floor 10,000,000,000."""
    tri = triager()
    owner = reporter()
    client = client_for(tri)
    data = padded(png(), 10_000_000)
    results: dict[str, tuple[int, int, bool]] = {}

    def attempt(label: str, used: int, free: int) -> None:
        monkeypatch.setattr(quota, "used_bytes", lambda: used)
        monkeypatch.setattr(quota, "free_bytes", lambda: free)
        item = make_item(owner)
        before = files_under(volume)
        response = upload(client, item, data)
        rows = Attachment.objects.filter(item_id=item.pk).count()
        results[label] = (response.status_code, rows, nothing_stored(volume, before) or rows == 1)
        if response.status_code == 400:
            assert QUOTA in body_of(response), label

    fifty = 50_000_000_000
    attempt("used 11,989,999,999", 11_989_999_999, fifty)
    attempt("used 11,990,000,000 (total exactly 12,000,000,000)", 11_990_000_000, fifty)
    attempt("used 11,990,000,001 (total 12,000,000,001)", 11_990_000_001, fifty)
    attempt("used 12,874,901,888 (12 GiB total)", 12_874_901_888, fifty)
    attempt("free 10,000,000,001", 0, 10_000_000_001)
    attempt("free 10,000,000,000 (exactly the floor)", 0, 10_000_000_000)
    attempt("free 9,999,999,999", 0, 9_999_999_999)
    attempt("free 9,900,000,000", 0, 9_900_000_000)
    accepted, refused = (302, 1, True), (400, 0, True)
    assert results == {
        "used 11,989,999,999": accepted,
        "used 11,990,000,000 (total exactly 12,000,000,000)": accepted,
        "used 11,990,000,001 (total 12,000,000,001)": refused,
        "used 12,874,901,888 (12 GiB total)": refused,
        "free 10,000,000,001": accepted,
        "free 10,000,000,000 (exactly the floor)": accepted,
        "free 9,999,999,999": refused,
        "free 9,900,000,000": refused,
    }
    assert len(files_under(volume)) == 4  # the four accepted uploads, nothing for the refused


# --- TC-221 ------------------------------------------------------------------------------------


@linux_only
@pytest.mark.tc("TC-221")
def test_three_simultaneous_uploads_two_run_and_the_third_is_503(
    start_worker: Any, settings: Any, volume: Path
) -> None:
    held = start_worker("hold8")  # every decode is held for 8 s (TC-221)
    point_at(settings, held)
    users = [triager("tri"), make_admin("adm"), make_admin("adm2")]
    items = [make_item(reporter(f"o{n}")) for n in range(3)]
    highest = [0]
    stop = threading.Event()
    listed: list[tuple[int, float]] = []  # (status, seconds) of every list request while held
    reader = client_for(users[2])
    reader.get("/items/")  # a warm-up request, before the uploads start

    def sample() -> None:
        """The worker's concurrent-job count every 100 ms (TC-221)."""
        while not stop.is_set():
            highest[0] = max(highest[0], held.children())
            time.sleep(0.1)

    def read_the_list() -> None:
        """The item list from another client, again and again while the decodes are held."""
        try:
            while not stop.is_set():
                began = time.perf_counter()
                response = reader.get("/items/")
                listed.append((response.status_code, time.perf_counter() - began))
                time.sleep(0.1)
        finally:
            connections.close_all()

    sampler = threading.Thread(target=sample, daemon=True)
    lister = threading.Thread(target=read_the_list, daemon=True)
    sampler.start()
    try:
        first = Background(lambda: upload(client_for(users[0]), items[0], png()))
        held.wait_for_children(1)
        second = Background(lambda: upload(client_for(users[1]), items[1], png()))
        held.wait_for_children(2)
        lister.start()  # from here both slots are taken and every decode is held for 8 s
        third = upload(client_for(users[2]), items[2], png())  # both slots are taken
        assert first.result().status_code == 302 and second.result().status_code == 302
    finally:
        stop.set()
        sampler.join(5)
        if lister.is_alive():
            lister.join(30)
    assert third.status_code == 503 and DOWN in body_of(third)
    assert Attachment.objects.filter(item_id=items[2].pk).count() == 0
    assert Attachment.objects.count() == 2 and len(files_under(volume)) == 2
    assert highest[0] == 2
    # The list answered 200 under 500 ms throughout: sampled for the whole time the decodes ran.
    assert len(listed) >= 10, f"the list was requested only {len(listed)} times"
    slowest = max(seconds for _, seconds in listed)
    assert {status for status, _ in listed} == {200}
    assert slowest < 0.5, f"the slowest list request took {slowest * 1000:.0f} ms"


# --- TC-222 ------------------------------------------------------------------------------------


@linux_only
@pytest.mark.tc("TC-222")
def test_a_decode_that_overruns_is_refused_and_the_worker_keeps_running(
    start_worker: Any, settings: Any, volume: Path
) -> None:
    hungry = start_worker("memory_slow")  # allocates 700 MiB, above RLIMIT_AS of 448 MiB
    healthy = start_worker("real")
    tri = triager()
    item = make_item(reporter())
    client = client_for(tri)
    point_at(settings, hungry)
    first = Background(lambda: upload(client_for(tri), item, png()))
    hungry.wait_for_children(1)
    watcher = client_for(tri)
    watcher.get("/items/")  # a warm-up request, so only the request itself is timed
    began = time.perf_counter()
    listing = watcher.get("/items/")  # while the first upload runs
    listed = time.perf_counter() - began
    assert listing.status_code == 200 and listed < 0.5, f"the list took {listed * 1000:.0f} ms"
    response = first.result()
    assert response.status_code == 400 and TYPE in body_of(response)
    assert Attachment.objects.count() == 0 and files_under(volume) == []
    assert ping(hungry.path)  # the child was killed, the worker keeps running

    point_at(settings, healthy)  # the hook is off
    assert upload(client, item, png()).status_code == 302


# --- TC-317 ------------------------------------------------------------------------------------


@linux_only
@pytest.mark.tc("TC-317")
def test_each_bad_image_is_400_upload_type_and_counts_one_attempt(
    start_worker: Any, settings: Any, volume: Path
) -> None:
    tri = triager()
    item = make_item(reporter())
    client = client_for(tri)
    memory = start_worker("memory")
    cpu = start_worker("spin")
    wall = start_worker("sleep")
    real = start_worker("real")
    cases = [
        ("a: memory above the limit", memory, png()),
        ("b: CPU above the limit", cpu, png()),
        ("c: held beyond the wall clock", wall, png()),
        ("d: 25,000,001 by 1 pixels", real, image_bytes("PNG", (25_000_001, 1), "1")),
        ("e: 201 frames", real, _animated_gif(201)),
    ]
    for label, found, data in cases:
        point_at(settings, found)
        attempts = UploadAttempt.objects.filter(user_id=tri.pk).count()
        response = upload(client, item, data)
        page = body_of(response)
        assert response.status_code == 400 and TYPE in page and DOWN not in page, label
        assert Attachment.objects.count() == 0 and files_under(volume) == [], label
        assert UploadAttempt.objects.filter(user_id=tri.pk).count() == attempts + 1, label
    point_at(settings, real)
    assert upload(client, item, png()).status_code == 302  # the control
