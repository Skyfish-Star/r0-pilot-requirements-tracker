"""INC-10 tests: the upload of an attachment (API-018; MOD-007, MOD-008, DAT-005, DAT-015).

TC-131 to TC-133, TC-136, TC-244, TC-245, TC-247 to TC-249, TC-254 to TC-259, TC-279, TC-318 and
TC-329 to TC-332 are the planned cases; the other tests have no TC and check what INC-10 builds
around them (the order of the checks, the paths, the cleanup, CSRF, the rename after the commit).
They need MariaDB, so they run in CI (CD-01) and are deselected locally with ``-m "not db"``.

Test hooks (test-cases.md, round 3, issue 26): the worker is a stub that replaces
``imgclient.process`` (``attachments_support.WorkerStub``): it can be blocked where the app waits
for the worker or held at a barrier. The files go to a temporary attachment root, the lock files
to a temporary directory, and the free space is a fixed value. Nothing here is a production
setting. Every value is generated.
"""

from __future__ import annotations

import io
import logging
import re
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import OperationalError, connection
from django.db.backends.mysql.base import DatabaseWrapper
from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart
from django.utils import timezone

from accounts.models import User
from accounts_support import csrf_token_of, make_user, new_client, notice_area, signed_in_client
from admin_support import make_admin, run_in_parallel
from attachments import files, handlers, imgclient, quota, service
from attachments.models import Attachment, UploadAttempt
from attachments_support import (
    Background,
    CountingPayload,
    WorkerStub,
    add_attachments,
    files_under,
    image_bytes,
    oversize_png,
    padded,
    png,
    upload,
)
from audit.models import AuditLog
from imgworker import jobs
from items.models import Item
from items_support import ensure_levels, make_item
from tracker.errors import MESSAGES
from tracker.messages import TEXT

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
    pytest.mark.urls("urls_accounts"),
]

TYPE = TEXT["msg.upload_type"]
COUNT = TEXT["msg.upload_count"]
SIZE = TEXT["msg.upload_size"]
QUOTA = TEXT["msg.upload_quota"]
DOWN = TEXT["msg.upload_down"]
TOO_MANY = TEXT["msg.too_many"]
FORBIDDEN = MESSAGES["msg.err_403"]
FINAL_NAME = re.compile(
    r"^[0-9a-f]{2}/[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}\.png$"
)


@pytest.fixture(autouse=True)
def priority_levels(transactional_db: None) -> None:
    ensure_levels()


@pytest.fixture(autouse=True)
def volume(settings: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A temporary attachment root with its ``incoming`` folder; lock files in a temporary folder.

    The socket path names a file that does not exist, so a test that does not use the ``worker``
    fixture meets an absent worker. The free space is fixed at 50 GB. The upload handler's
    temporary files are recorded: at the end of every test each one must have been closed by the
    view itself (CD-10), and the temporary folder holds nothing but the per-user lock files.
    """
    root = tmp_path / "attachments"
    (root / "incoming").mkdir(parents=True)
    locks = tmp_path / "locks"
    locks.mkdir()
    settings.TRACKER_ATTACHMENT_ROOT = str(root)
    settings.TRACKER_UPLOAD_LOCK_DIR = str(locks)
    settings.TRACKER_IMGWORKER_SOCKET = str(tmp_path / "absent.sock")
    monkeypatch.setattr(quota, "free_bytes", lambda: 50_000_000_000)

    created: list[Any] = []
    closed_by_view: list[Any] = []
    real_temporary_file = handlers.tempfile.TemporaryFile
    real_close = handlers.CappedUploadHandler.close

    def recording_temporary_file(*args: Any, **kwargs: Any) -> Any:
        handle = real_temporary_file(*args, **kwargs)
        created.append(handle)
        return handle

    def recording_close(self: Any) -> None:
        if self.spool is not None:
            closed_by_view.append(self.spool)
        real_close(self)

    monkeypatch.setattr(handlers.tempfile, "TemporaryFile", recording_temporary_file)
    monkeypatch.setattr(handlers.CappedUploadHandler, "close", recording_close)
    yield root
    monkeypatch.undo()
    assert all(any(handle is seen for seen in closed_by_view) for handle in created)
    assert all(handle.closed for handle in created)
    assert [p.name for p in locks.iterdir() if not p.name.startswith("upload-")] == []


@pytest.fixture
def worker(monkeypatch: pytest.MonkeyPatch) -> WorkerStub:
    stub = WorkerStub()
    monkeypatch.setattr(imgclient, "process", stub)
    return stub


def client_for(user: User, **kwargs: Any) -> Any:
    return signed_in_client(user, raise_request_exception=False, **kwargs)


def reporter(prefix: str = "rep") -> User:
    return make_user("Reporter", prefix=prefix)


def triager(prefix: str = "tri") -> User:
    return make_user("Triager", prefix=prefix)


def body_of(response: Any) -> str:
    return str(response.content.decode())


def attempts(user: User) -> int:
    return UploadAttempt.objects.filter(user_id=user.pk).count()


def attempts_seen_from_another_connection(user: User) -> int:
    """The attempt count as a second database connection sees it (the row is committed)."""
    other = connection.copy()
    try:
        with other.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) FROM `tracker_ops`.`upload_attempt` WHERE user_id = %s",
                [user.pk],
            )
            return int(cursor.fetchone()[0])
    finally:
        other.close()


def not_removed(item: Item) -> int:
    return Attachment.objects.filter(item_id=item.pk, removed_at__isnull=True).count()


def audit_rows(action: str) -> list[AuditLog]:
    return list(AuditLog.objects.filter(action=action).order_by("id"))


def nothing_stored(volume: Path) -> None:
    assert Attachment.objects.count() == 0
    assert files_under(volume) == []
    assert sorted(path.name for path in volume.iterdir()) == ["incoming"]  # no <aa> folder


def assert_fragment(response: Any, status: int, text: str) -> None:
    assert response.status_code == status
    assert response["X-Error-Fragment"] == "1"
    body = body_of(response)
    assert "<html" not in body and text in body


def move_status(client: Any, item: Item, to: str) -> Any:
    version = Item.objects.get(pk=item.pk).version
    return client.post(f"/items/{item.pk}/status", {"to": to, "version": version})


# --- TC-131: each role uploads to the item it may ---------------------------------------------


@pytest.mark.tc("TC-131")
def test_reporter_assignee_triager_and_admin_each_upload_a_png_to_their_item(
    worker: WorkerStub, volume: Path
) -> None:
    owner = reporter("owner")
    rep, asg, tri, adm = reporter("rep"), reporter("asg"), triager(), make_admin()
    cases = [
        (rep, make_item(rep, status="New")),
        (asg, make_item(owner, status="In progress", assignee=asg)),
        (tri, make_item(owner, status="Ready for testing")),
        (adm, make_item(owner, status="Completed")),
    ]
    for user, item in cases:
        response = upload(client_for(user), item, png())
        assert response.status_code == 302, body_of(response)
        assert response["Location"] == f"/items/{item.pk}/?notice=attachment_uploaded"
    assert Attachment.objects.count() == 4  # 4 uploads, 4 rows
    for user, item in cases:
        rows = list(Attachment.objects.filter(item_id=item.pk))
        assert [row.uploaded_by_id for row in rows] == [user.pk]
        assert files.final_path(rows[0].uuid, rows[0].format_code).is_file()
    assert len(files_under(volume)) == 4 and not [
        name for name in files_under(volume) if name.startswith("incoming/")
    ]
    assert worker.in_transaction == [False] * 4  # the worker is called with no transaction open


@pytest.mark.tc("TC-138")
def test_an_upload_stores_the_re_encoded_file_and_audits_it(
    worker: WorkerStub, volume: Path
) -> None:
    tri = triager()
    item = make_item(reporter())
    before = Item.objects.get(pk=item.pk)
    source = image_bytes("PNG", (11, 5))
    response = upload(client_for(tri), item, source)
    assert response.status_code == 302
    row = Attachment.objects.get()
    expected = jobs.run_job(source)[1]
    stored = files.final_path(row.uuid, row.format_code).read_bytes()
    assert stored == expected
    assert (row.format_code, row.size_bytes, row.uploaded_by_id) == (1, len(expected), tri.pk)
    assert row.removed_at is None and row.removed_by_id is None
    assert FINAL_NAME.match(files_under(volume)[0])
    after = Item.objects.get(pk=item.pk)
    assert after.updated_at > before.updated_at and after.version == before.version
    entry = audit_rows("attachment_upload")
    assert len(entry) == 1
    assert (entry[0].actor_user_id, entry[0].target_type, entry[0].target_id, entry[0].detail) == (
        tri.pk,
        "attachment",
        row.pk,
        None,
    )


@pytest.mark.parametrize(
    ("fmt", "code", "extension"), [("JPEG", 2, "jpg"), ("WEBP", 3, "webp"), ("GIF", 4, "gif")]
)
def test_the_stored_type_and_extension_come_from_the_decoded_content(
    worker: WorkerStub, volume: Path, fmt: str, code: int, extension: str
) -> None:
    # Named and typed as a PNG, it is a JPEG (or WebP or GIF): the content decides.
    response = upload(client_for(triager()), make_item(reporter()), image_bytes(fmt))
    assert response.status_code == 302
    row = Attachment.objects.get()
    assert row.format_code == code
    assert files_under(volume) == [f"{str(row.uuid)[:2]}/{row.uuid}.{extension}"]


@pytest.mark.tc("TC-138")
def test_a_hostile_file_name_and_type_never_reach_a_path_or_the_database(
    worker: WorkerStub, volume: Path, tmp_path: Path
) -> None:
    names = ["../../evil.php", r"a/b\c.png", "con.png", "x" * 300 + ".png", "%2e%2e/y.png"]
    tri = triager()
    item = make_item(reporter())
    for name in names:
        response = upload(client_for(tri), item, png(), name=name, content_type="text/html")
        assert response.status_code == 302
    stored = files_under(volume)
    assert len(stored) == len(names)
    assert all(FINAL_NAME.match(name) for name in stored)  # <aa>/<uuid4>.png and nothing else
    assert sorted(path.name for path in tmp_path.iterdir()) == ["attachments", "locks"]
    assert [path.name for path in volume.iterdir() if path.is_file()] == []
    assert list((volume / "incoming").iterdir()) == []


@pytest.mark.tc("TC-137")
def test_metadata_in_the_upload_is_not_in_the_stored_file(worker: WorkerStub) -> None:
    from PIL import Image, PngImagePlugin

    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", "SECRET-MARKER-4711")
    source = io.BytesIO()
    Image.new("RGB", (6, 6)).save(source, "PNG", pnginfo=info)
    assert b"SECRET-MARKER-4711" in source.getvalue()
    response = upload(client_for(triager()), make_item(reporter()), source.getvalue())
    assert response.status_code == 302
    row = Attachment.objects.get()
    assert b"SECRET-MARKER-4711" not in files.final_path(row.uuid, 1).read_bytes()


# --- TC-132: the limit of five ----------------------------------------------------------------


@pytest.mark.tc("TC-132")
def test_a_fifth_attachment_is_accepted_a_sixth_is_refused_and_a_race_gives_exactly_one(
    worker: WorkerStub, volume: Path
) -> None:
    owner = reporter()
    tri, adm = triager(), make_admin()
    item = make_item(owner)
    add_attachments(item, tri, 4)
    assert upload(client_for(tri), item, png()).status_code == 302  # the fifth
    assert not_removed(item) == 5
    sixth = upload(client_for(tri), item, png())
    assert sixth.status_code == 400 and COUNT in body_of(sixth)
    assert not_removed(item) == 5

    other = make_item(owner)
    add_attachments(other, tri, 4)
    results = run_in_parallel(
        [
            lambda: int(upload(client_for(tri), other, png()).status_code),
            lambda: int(upload(client_for(adm), other, png()).status_code),
        ]
    )
    assert sorted(results) == [302, 400]  # exactly one is accepted
    assert not_removed(other) == 5


# --- TC-133: only PNG, JPEG, WebP and GIF -----------------------------------------------------

NOT_IMAGES = {
    "pdf": (b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n", "a.pdf", "application/pdf"),
    "html": (b"<!DOCTYPE html><html><body>x</body></html>", "a.html", "text/html"),
    "svg": (
        b"<svg xmlns='http://www.w3.org/2000/svg' width='4' height='4'><rect/></svg>",
        "a.svg",
        "image/svg+xml",
    ),
}


@pytest.mark.tc("TC-133")
@pytest.mark.parametrize("kind", sorted(NOT_IMAGES))
def test_a_pdf_an_html_file_and_an_svg_are_refused_with_the_type_message(
    worker: WorkerStub, volume: Path, kind: str
) -> None:
    data, name, content_type = NOT_IMAGES[kind]
    response = upload(
        client_for(triager()), make_item(reporter()), data, name=name, content_type=content_type
    )
    assert response.status_code == 400
    assert "File type not allowed. Allowed types: PNG, JPEG, WebP, GIF." in body_of(response)
    nothing_stored(volume)


def test_a_png_named_and_typed_as_a_pdf_is_still_accepted(worker: WorkerStub) -> None:
    response = upload(
        client_for(triager()),
        make_item(reporter()),
        png(),
        name="report.pdf",
        content_type="application/pdf",
    )
    assert response.status_code == 302 and Attachment.objects.count() == 1


# --- TC-136: the size cap is counted while the body is read -----------------------------------


@pytest.mark.tc("TC-136")
def test_a_file_of_exactly_10_000_000_bytes_is_accepted_and_one_byte_more_is_refused(
    worker: WorkerStub, volume: Path
) -> None:
    tri = triager()
    item = make_item(reporter())
    accepted = upload(client_for(tri), item, padded(png(), 10_000_000))
    assert accepted.status_code == 302 and Attachment.objects.count() == 1
    refused = upload(client_for(tri), item, padded(png(), 10_000_001))
    assert refused.status_code == 413 and SIZE in body_of(refused)
    assert Attachment.objects.count() == 1 and len(files_under(volume)) == 1
    assert worker.calls == 1  # the oversize file never reached the worker


# --- TC-244: the worker call holds no database lock -------------------------------------------


@pytest.mark.tc("TC-244")
def test_a_status_change_completes_while_the_decode_is_blocked(worker: WorkerStub) -> None:
    tri, adm = triager(), make_admin()
    item = make_item(reporter())
    worker.block()
    pending = Background(lambda: upload(client_for(tri), item, png()))
    assert worker.entered.wait(20), "the upload did not reach the worker"
    started = time.monotonic()
    moved = move_status(client_for(adm), item, "In progress")
    assert time.monotonic() - started < 2
    assert moved.status_code == 302
    assert Item.objects.get(pk=item.pk).status == "In progress"
    assert Attachment.objects.count() == 0  # the upload is still waiting for the worker
    worker.release.set()
    assert pending.result().status_code == 302
    assert Attachment.objects.filter(item_id=item.pk).count() == 1
    assert worker.in_transaction == [False]


# --- TC-245 and TC-332: nothing is left behind on a failure ------------------------------------


@pytest.mark.tc("TC-245")
def test_an_exception_in_phase_b_leaves_no_file_and_no_row(
    worker: WorkerStub, volume: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tri = triager()
    item = make_item(reporter())

    def before_the_insert(*args: Any, **kwargs: Any) -> bool:
        raise RuntimeError("forced before the insert")

    with monkeypatch.context() as patch:  # step 1: inside atomic(), before the insert
        patch.setattr(service, "can", before_the_insert)
        response = upload(client_for(tri), item, png())
    assert response.status_code == 500
    nothing_stored(volume)

    def after_the_insert(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("forced after the insert")

    with monkeypatch.context() as patch:  # step 2: inside atomic(), after the insert
        patch.setattr(service.audit, "record", after_the_insert)
        response = upload(client_for(tri), item, png())
    assert response.status_code == 500
    nothing_stored(volume)
    assert Item.objects.get(pk=item.pk).updated_at == item.updated_at  # rolled back with the rest
    # and the next upload works: nothing was left in a bad state
    assert upload(client_for(tri), item, png()).status_code == 302
    assert Attachment.objects.count() == 1 and len(files_under(volume)) == 1


@pytest.mark.tc("TC-332")
def test_a_failing_commit_leaves_no_final_file_no_row_and_no_part_file(
    worker: WorkerStub, volume: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tri = triager()
    item = make_item(reporter())

    client = client_for(tri)  # created first: creating a session commits too
    real_commit = DatabaseWrapper.commit
    real_store = service.store
    state = {"inside": False, "failed": 0}

    def armed_store(*args: Any, **kwargs: Any) -> Any:
        state["inside"] = True
        try:
            return real_store(*args, **kwargs)
        finally:
            state["inside"] = False

    def deadlock(self: Any) -> None:
        # Only the COMMIT of the phase B transaction fails; every other commit is the real one.
        if state["inside"]:
            state["failed"] += 1
            raise OperationalError(1213, "Deadlock found when trying to get lock; try restarting")
        real_commit(self)

    with monkeypatch.context() as patch:
        patch.setattr(service, "store", armed_store)
        patch.setattr(DatabaseWrapper, "commit", deadlock)
        response = upload(client, item, png())
    assert state["failed"] == 1  # the commit of the phase B atomic() was reached and failed
    assert response.status_code == 500
    nothing_stored(volume)  # no two-character folder, no row, the .part file is deleted


def test_the_staging_file_is_renamed_only_when_the_commit_succeeds_and_a_failed_rename_is_logged(
    worker: WorkerStub, volume: Path, monkeypatch: pytest.MonkeyPatch, caplog: Any
) -> None:
    def disk_fault(part: Path, final: Path) -> None:
        raise OSError("disk fault")

    with monkeypatch.context() as patch, caplog.at_level(logging.ERROR, "tracker.attachments"):
        patch.setattr(files, "move_into_place", disk_fault)
        response = upload(client_for(triager()), make_item(reporter()), png())
    # The row is committed, so the user sees success; the row has no file (delivery answers 404,
    # INC-11), an ERROR line names the attachment, and the .part file stays for the sweep.
    assert response.status_code == 302
    row = Attachment.objects.get()
    assert f"attachment {row.pk}:" in caplog.text
    assert files_under(volume) == [f"incoming/{row.uuid}.part"]


# --- TC-247, TC-318 and TC-330: the attempt log and the hourly rate ---------------------------


@pytest.mark.tc("TC-247")
def test_the_31st_attempt_in_an_hour_is_429_before_the_body_is_read(
    worker: WorkerStub, clock: Any
) -> None:
    rep = reporter()
    item = make_item(rep)
    pdf = NOT_IMAGES["pdf"]
    client = client_for(rep)
    for _ in range(30):
        refused = upload(client, item, pdf[0], name=pdf[1], content_type=pdf[2])
        assert refused.status_code == 400
    assert attempts(rep) == 30

    body = encode_multipart(BOUNDARY, {"file": SimpleUploadedFile("a.png", png(), "image/png")})
    payload = CountingPayload(body)
    rate_limited = client.generic(
        "POST",
        f"/items/{item.pk}/attachments",
        body,
        content_type=MULTIPART_CONTENT,
        **{"wsgi.input": payload},
    )
    assert rate_limited.status_code == 429 and TOO_MANY in body_of(rate_limited)
    assert payload.reads <= 1  # at most one chunk of the body (in fact none)
    assert attempts(rep) == 31

    clock.advance(minutes=59, seconds=59)  # 59 min 59 s after the first attempt
    assert upload(client_for(rep), item, png()).status_code == 429
    clock.advance(seconds=2)  # 1 h 00 min 01 s after the first attempt
    assert upload(client_for(rep), item, png()).status_code == 302
    assert Attachment.objects.filter(item_id=item.pk).count() == 1


@pytest.mark.tc("TC-318")
def test_a_decode_failure_uses_an_allowance_and_the_31st_attempt_is_429(
    worker: WorkerStub, volume: Path, clock: Any
) -> None:
    tri = triager()
    item = make_item(reporter())
    client = client_for(tri)
    big = oversize_png()  # 5,001 by 5,000 pixels: over the pixel limit
    for _ in range(29):
        refused = upload(client, item, big)
        assert refused.status_code == 400 and TYPE in body_of(refused)
    assert upload(client, item, png()).status_code == 302  # the 30th attempt
    assert len(files_under(volume)) == 1
    limited = upload(client, item, png())  # the 31st
    assert limited.status_code == 429 and TOO_MANY in body_of(limited)
    assert Attachment.objects.count() == 1 and len(files_under(volume)) == 1
    assert attempts(tri) == 31


@pytest.mark.tc("TC-330")
def test_every_refused_attempt_adds_exactly_one_row_that_a_second_connection_sees(
    worker: WorkerStub, volume: Path, clock: Any
) -> None:
    tri = triager()
    item = make_item(reporter())
    client = client_for(tri)

    def run(data: bytes, status: int) -> None:
        before = attempts_seen_from_another_connection(tri)
        assert upload(client, item, data).status_code == status
        assert attempts_seen_from_another_connection(tri) == before + 1
        nothing_stored(volume)

    run(padded(png(), 10_000_001), 413)  # (a) over the size cap
    run(png()[:30], 400)  # (b) a corrupt image: a decode failure
    UploadAttempt.objects.bulk_create(
        [UploadAttempt(user_id=tri.pk, attempted_at=clock()) for _ in range(28)]
    )
    assert attempts_seen_from_another_connection(tri) == 30
    run(png(), 429)  # (c) the 31st attempt


def test_an_attempt_that_was_not_authorised_leaves_no_row(worker: WorkerStub) -> None:
    rep = reporter()
    someone_elses = make_item(reporter("other"))
    response = upload(client_for(rep), someone_elses, png())
    assert response.status_code == 403
    assert attempts(rep) == 0 and worker.calls == 0
    assert [(e.actor_user_id, e.target_type, e.target_id) for e in audit_rows("access_denied")] == [
        (rep.pk, "item", someone_elses.pk)
    ]


# --- TC-248 and TC-259: one worker job at a time per user ----------------------------------------


@pytest.mark.tc("TC-248")
def test_a_second_upload_of_one_user_is_429_with_retry_after_while_the_first_waits(
    worker: WorkerStub, volume: Path
) -> None:
    rep = reporter()
    item = make_item(rep)
    worker.block()
    first = Background(lambda: upload(client_for(rep), item, png()))
    assert worker.entered.wait(20)
    second = upload(client_for(rep), item, image_bytes("JPEG"))
    assert second.status_code == 429
    assert second["Retry-After"] and TOO_MANY in body_of(second)
    assert Attachment.objects.count() == 0 and files_under(volume) == []
    assert worker.calls == 1  # the second upload never reached the worker
    worker.release.set()
    assert first.result().status_code == 302
    assert Attachment.objects.count() == 1 and len(files_under(volume)) == 1
    assert upload(client_for(rep), item, png()).status_code == 302  # the lock was released


@pytest.mark.tc("TC-259")
def test_the_second_parallel_upload_under_htmx_is_the_too_many_fragment(
    worker: WorkerStub,
) -> None:
    rep = reporter()
    item = make_item(rep)
    worker.block()
    first = Background(lambda: upload(client_for(rep), item, png(), htmx=True))
    assert worker.entered.wait(20)
    second = upload(client_for(rep), item, png(), htmx=True)
    assert_fragment(second, 429, TOO_MANY)
    worker.release.set()
    assert first.result().status_code == 200  # the attachments panel (INC-11)


# --- TC-249 and TC-258: the worker is absent --------------------------------------------------


@pytest.mark.tc("TC-249")
def test_without_a_worker_socket_the_upload_is_503_upload_down_and_stores_nothing(
    volume: Path,
) -> None:
    tri = triager()
    response = upload(client_for(tri), make_item(reporter()), png())
    assert response.status_code == 503 and DOWN in body_of(response)
    nothing_stored(volume)
    assert attempts(tri) == 1


@pytest.mark.tc("TC-258")
def test_without_a_worker_socket_the_htmx_answer_is_the_upload_down_fragment(
    volume: Path,
) -> None:
    response = upload(client_for(triager()), make_item(reporter()), png(), htmx=True)
    assert_fragment(response, 503, DOWN)
    assert MESSAGES["msg.err_503_restore"] not in body_of(response)
    nothing_stored(volume)


@pytest.mark.parametrize(
    ("error", "status", "text"),
    [
        (imgclient.WorkerBusy, 503, DOWN),
        (imgclient.WorkerDown, 503, DOWN),
        (imgclient.ProtocolViolation, 503, DOWN),
        (imgclient.DecodeFailed, 400, TYPE),
    ],
)
def test_each_worker_outcome_that_is_not_an_image_stores_nothing(
    monkeypatch: pytest.MonkeyPatch, volume: Path, error: type[Exception], status: int, text: str
) -> None:
    def refuse(data: bytes) -> imgclient.Processed:
        raise error

    monkeypatch.setattr(imgclient, "process", refuse)
    response = upload(client_for(triager()), make_item(reporter()), png())
    assert response.status_code == status and text in body_of(response)
    nothing_stored(volume)


# --- TC-254 to TC-259: the HTMX refusals (a fragment, X-Error-Fragment) ------------------------


@pytest.mark.tc("TC-254")
def test_htmx_pdf_is_the_type_fragment(worker: WorkerStub, volume: Path) -> None:
    data, name, content_type = NOT_IMAGES["pdf"]
    response = upload(
        client_for(triager()),
        make_item(reporter()),
        data,
        name=name,
        content_type=content_type,
        htmx=True,
    )
    assert_fragment(response, 400, TYPE)
    nothing_stored(volume)


@pytest.mark.tc("TC-255")
def test_htmx_sixth_attachment_is_the_count_fragment(worker: WorkerStub, volume: Path) -> None:
    tri = triager()
    item = make_item(reporter())
    add_attachments(item, tri, 5)
    response = upload(client_for(tri), item, png(), htmx=True)
    assert_fragment(response, 400, COUNT)
    assert not_removed(item) == 5 and files_under(volume) == []


@pytest.mark.tc("TC-256")
def test_htmx_oversize_image_is_the_size_fragment_with_413(
    worker: WorkerStub, volume: Path
) -> None:
    response = upload(
        client_for(triager()), make_item(reporter()), padded(png(), 10_000_001), htmx=True
    )
    assert_fragment(response, 413, SIZE)
    nothing_stored(volume)


@pytest.mark.tc("TC-257")
def test_htmx_over_the_quota_is_the_quota_fragment(
    worker: WorkerStub, volume: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        quota, "used_bytes", lambda: quota.QUOTA_BYTES
    )  # used plus the file is over
    response = upload(client_for(triager()), make_item(reporter()), png(), htmx=True)
    assert_fragment(response, 400, QUOTA)
    nothing_stored(volume)
    assert worker.calls == 0


def test_the_quota_counts_removed_files_that_are_still_queued_for_the_purge(
    worker: WorkerStub,
) -> None:
    from attachments.models import PurgeQueueEntry

    tri = triager()
    item = make_item(reporter())
    queued, kept = add_attachments(item, tri, 2)
    Attachment.objects.filter(pk=queued.pk).update(
        size_bytes=6_000_000, removed_at=timezone.now(), removed_by_id=tri.pk
    )
    Attachment.objects.filter(pk=kept.pk).update(size_bytes=5_000_000)
    assert quota.used_bytes() == 5_000_000  # a removed file that is not queued is not counted
    PurgeQueueEntry.objects.create(attachment_uuid=queued.uuid, format_code=1)
    assert quota.used_bytes() == 11_000_000  # queued for the purge: still counts (SEC-092)


# --- TC-279: the redirect and the notice -------------------------------------------------------


@pytest.mark.tc("TC-279")
def test_a_plain_upload_redirects_to_the_item_page_that_shows_the_notice_once(
    worker: WorkerStub,
) -> None:
    client = client_for(triager())
    item = make_item(reporter())
    response = upload(client, item, png())
    assert response.status_code == 302
    assert response["Location"] == f"/items/{item.pk}/?notice=attachment_uploaded"
    page = body_of(client.get(response["Location"]))
    assert page.count(TEXT["msg.attachment_uploaded"]) == 1
    assert TEXT["msg.attachment_uploaded"] in notice_area(page)


def test_an_htmx_upload_answers_the_attachments_panel_with_the_notice(worker: WorkerStub) -> None:
    # INC-11 correction: the interim ``HX-Redirect`` answer of INC-10 is replaced by the panel
    # fragment that the design names (API-018, SCR-010, DC-006).
    item = make_item(reporter())
    response = upload(client_for(triager()), item, png(), htmx=True)
    assert response.status_code == 200
    assert "HX-Redirect" not in response
    body = body_of(response)
    assert body.count(TEXT["msg.attachment_uploaded"]) == 1 and 'id="attachments-panel"' in body
    row = Attachment.objects.get(item_id=item.pk)
    assert f"/items/{item.pk}/attachments/{row.pk}/inline" in body


# --- TC-329: two uploads race for the fifth place ----------------------------------------------


@pytest.mark.tc("TC-329")
def test_two_uploads_that_both_passed_the_count_check_give_exactly_five_attachments(
    worker: WorkerStub, volume: Path
) -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT @@transaction_isolation")
        assert str(cursor.fetchone()[0]).upper().replace("-", " ") == "READ COMMITTED"
    tri, adm = triager(), make_admin()
    item = make_item(reporter())
    add_attachments(item, tri, 4)
    # Each decode waits for the other: both uploads have passed the phase A count check (it comes
    # before the worker call) when the barrier opens, so the count in phase B decides.
    worker.barrier = threading.Barrier(2)
    results = run_in_parallel(
        [
            lambda: upload(client_for(tri), item, png()),
            lambda: upload(client_for(adm), item, png()),
        ]
    )
    statuses = sorted(int(response.status_code) for response in results)
    assert statuses == [302, 400]
    refused = next(response for response in results if response.status_code == 400)
    assert COUNT in body_of(refused)
    assert not_removed(item) == 5
    stored = files_under(volume)
    assert not [name for name in stored if name.startswith("incoming/")]
    assert len(stored) == 1  # only the accepted upload has a file, at its final path
    accepted = Attachment.objects.filter(item_id=item.pk).order_by("-id").first()
    assert accepted is not None
    assert files.final_path(accepted.uuid, accepted.format_code).is_file()
    assert worker.calls == 2


# --- TC-331: the right is lost while the worker runs -------------------------------------------


def _case_a() -> tuple[User, Item, Callable[[], None]]:
    rep = reporter("rep")
    item = make_item(rep, status="New")
    tri = triager()

    def lose() -> None:
        assert move_status(client_for(tri), item, "In progress").status_code == 302

    return rep, item, lose


def _case_b() -> tuple[User, Item, Callable[[], None]]:
    asg = reporter("asg")
    item = make_item(reporter("owner"), status="In progress", assignee=asg)
    tri = triager()

    def lose() -> None:
        tri_client = client_for(tri)
        assert move_status(tri_client, item, "Ready for testing").status_code == 302
        assert move_status(tri_client, item, "Completed").status_code == 302

    return asg, item, lose


def _case_c() -> tuple[User, Item, Callable[[], None]]:
    asg = reporter("asg")
    rep2 = reporter("rep2")
    item = make_item(reporter("owner"), status="In progress", assignee=asg)
    tri = triager()

    def lose() -> None:
        version = Item.objects.get(pk=item.pk).version
        moved = client_for(tri).post(
            f"/items/{item.pk}/assignee", {"assignee": rep2.pk, "version": version}
        )
        assert moved.status_code == 302

    return asg, item, lose


@pytest.mark.tc("TC-331")
@pytest.mark.parametrize("case", [_case_a, _case_b, _case_c], ids=["a", "b", "c"])
def test_an_upload_whose_right_is_gone_after_the_decode_is_403_and_stores_nothing(
    worker: WorkerStub, volume: Path, case: Callable[[], tuple[User, Item, Callable[[], None]]]
) -> None:
    uploader, item, lose_the_right = case()
    worker.block()
    pending = Background(lambda: upload(client_for(uploader), item, png(), htmx=True))
    assert worker.entered.wait(20)
    lose_the_right()
    worker.release.set()
    response = pending.result()
    assert_fragment(response, 403, FORBIDDEN)
    nothing_stored(volume)
    denied = AuditLog.objects.filter(action="access_denied", actor_user_id=uploader.pk)
    assert denied.count() == 1
    assert (denied[0].target_type, denied[0].target_id) == ("item", item.pk)
    assert attempts(uploader) == 1  # the attempt was authorised when it started


# --- checks around the endpoint ----------------------------------------------------------------


def test_an_unknown_item_is_404_an_anonymous_request_goes_to_login_and_a_get_is_405(
    worker: WorkerStub,
) -> None:
    tri = triager()
    item = make_item(reporter())
    client = client_for(tri)
    missing = client.post("/items/999999/attachments", {"file": SimpleUploadedFile("a.png", png())})
    assert missing.status_code == 404
    anonymous = new_client(raise_request_exception=False)
    response = upload(anonymous, item, png())
    assert response.status_code == 302 and response["Location"].startswith("/login")
    assert client.get(f"/items/{item.pk}/attachments").status_code == 405
    assert Attachment.objects.count() == 0 and worker.calls == 0


def test_a_missing_empty_misnamed_or_doubled_file_part_is_refused(
    worker: WorkerStub, volume: Path
) -> None:
    client = client_for(triager())
    item = make_item(reporter())
    path = f"/items/{item.pk}/attachments"
    generic = MESSAGES["msg.err_400"]
    assert generic in body_of(client.post(path, {"note": "no file"}))
    assert generic in body_of(upload(client, item, png(), field="image"))
    two = client.post(
        path, {"file": [SimpleUploadedFile("a.png", png()), SimpleUploadedFile("b.png", png())]}
    )
    assert two.status_code == 400 and generic in body_of(two)
    empty = upload(client, item, b"")
    assert empty.status_code == 400 and TYPE in body_of(empty)
    assert worker.calls == 0  # the worker protocol reserves length 0 for its ping
    nothing_stored(volume)


def test_the_upload_checks_the_csrf_token_after_the_rate_check(
    worker: WorkerStub, volume: Path
) -> None:
    """The view is exempt from the middleware check and runs the same check itself (CSRF proof)."""
    tri = triager()
    item = make_item(reporter())
    client = client_for(tri, enforce_csrf_checks=True)
    refused = upload(client, item, png())
    assert refused.status_code == 403
    wrong = client.post(
        f"/items/{item.pk}/attachments",
        {"csrfmiddlewaretoken": "x" * 64, "file": SimpleUploadedFile("a.png", png())},
        HTTP_ORIGIN="https://testserver",
    )
    assert wrong.status_code == 403
    nothing_stored(volume)
    assert worker.calls == 0

    token = csrf_token_of(body_of(client.get(f"/items/{item.pk}/")))
    accepted = client.post(
        f"/items/{item.pk}/attachments",
        {"csrfmiddlewaretoken": token, "file": SimpleUploadedFile("a.png", png())},
        HTTP_ORIGIN="https://testserver",
    )
    assert accepted.status_code == 302
    by_header = client.post(
        f"/items/{item.pk}/attachments",
        {"file": SimpleUploadedFile("a.png", png())},
        HTTP_ORIGIN="https://testserver",
        HTTP_X_CSRFTOKEN=token,
        HTTP_HX_REQUEST="true",
    )
    assert by_header.status_code == 200
    assert Attachment.objects.count() == 2
