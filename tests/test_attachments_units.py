"""INC-10 tests of the pieces of the upload pipeline that need no database (MOD-007).

The upload handler (cap counted while reading), the staging and final paths, the per-user lock and
the quota arithmetic. They run locally. They back TC-136, TC-245, TC-248 and TC-247 (which are
proved end to end in ``test_attachments_upload.py``) and map to no TC of their own.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory

from attachments import files, quota
from attachments.handlers import MAX_UPLOAD_BYTES, CappedUploadHandler
from attachments.userlock import UserBusy, user_worker_lock
from attachments_support import CountingPayload, files_under, padded, png


def parsed(
    parts: dict[str, Any], *, counting: bool = False
) -> tuple[Any, CappedUploadHandler, CountingPayload | None]:
    from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart

    body = encode_multipart(BOUNDARY, parts)
    extra: dict[str, Any] = {}
    payload = None
    if counting:
        payload = CountingPayload(body)
        extra["wsgi.input"] = payload
    request = RequestFactory().generic(
        "POST", "/items/1/attachments", data=body, content_type=MULTIPART_CONTENT, **extra
    )
    handler = CappedUploadHandler(request)
    request.upload_handlers = [handler]
    request.FILES  # noqa: B018 - reading it parses the body through the handler
    return request, handler, payload


def test_a_file_of_exactly_the_cap_is_kept_and_one_byte_more_is_not() -> None:
    assert MAX_UPLOAD_BYTES == 10_000_000
    request, handler, _ = parsed({"file": SimpleUploadedFile("a.png", padded(png(), 10_000_000))})
    assert request.FILES["file"].size == 10_000_000
    assert not handler.too_large and not handler.rejected

    request, handler, _ = parsed({"file": SimpleUploadedFile("a.png", padded(png(), 10_000_001))})
    assert handler.too_large
    assert len(request.FILES) == 0


def test_the_body_is_not_read_to_its_end_once_the_cap_is_passed() -> None:
    size = MAX_UPLOAD_BYTES + 5_000_000
    request, handler, payload = parsed(
        {"file": SimpleUploadedFile("a.png", b"\x00" * size)}, counting=True
    )
    assert payload is not None
    assert len(request.FILES) == 0 and handler.too_large
    # the parse stops at the first chunk over the cap: it read about the cap, not the whole body
    assert MAX_UPLOAD_BYTES < payload.read_bytes < size
    assert handler.size <= MAX_UPLOAD_BYTES + 1_000_000  # at most one more chunk


def test_a_second_file_part_or_another_field_name_is_flagged_and_not_kept() -> None:
    first = SimpleUploadedFile("a.png", png())
    second = SimpleUploadedFile("b.png", png())
    request, handler, _ = parsed({"file": [first, second]})
    assert handler.rejected
    assert len(request.FILES.getlist("file")) == 1  # only the first part was kept

    request, handler, _ = parsed({"image": SimpleUploadedFile("a.png", png())})
    assert handler.rejected and len(request.FILES) == 0


def test_the_client_file_name_and_type_play_no_part_in_any_path(
    settings: Any, tmp_path: Path
) -> None:
    settings.TRACKER_ATTACHMENT_ROOT = str(tmp_path)
    token = uuid.uuid4()
    assert files.part_path(token) == tmp_path / "incoming" / f"{token}.part"
    for code, extension in ((1, "png"), (2, "jpg"), (3, "webp"), (4, "gif")):
        assert files.final_path(token, code) == tmp_path / str(token)[:2] / f"{token}.{extension}"
    with pytest.raises(KeyError):
        files.final_path(token, 5)  # only the four format codes of the allowlist build a path


def test_a_staging_file_is_written_and_synced_and_removed_if_the_write_fails(
    settings: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.TRACKER_ATTACHMENT_ROOT = str(tmp_path)
    (tmp_path / "incoming").mkdir()
    synced: list[int] = []
    real_fsync = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: (synced.append(fd), real_fsync(fd))[1])
    path = files.write_part(uuid.uuid4(), b"payload")
    assert path.read_bytes() == b"payload" and len(synced) == 1

    def failing_fsync(fd: int) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "fsync", failing_fsync)
    with pytest.raises(OSError, match="disk full"):
        files.write_part(uuid.uuid4(), b"payload")
    assert files_under(tmp_path) == [f"incoming/{path.name}"]  # the failed one left nothing


def test_the_rename_creates_the_two_character_directory_and_replaces_atomically(
    settings: Any, tmp_path: Path
) -> None:
    settings.TRACKER_ATTACHMENT_ROOT = str(tmp_path)
    (tmp_path / "incoming").mkdir()
    token = uuid.uuid4()
    part = files.write_part(token, b"abc")
    final = files.final_path(token, 1)
    assert not final.parent.exists()  # no final-path directory before the commit
    files.move_into_place(part, final)
    assert final.read_bytes() == b"abc" and files_under(tmp_path) == [
        f"{str(token)[:2]}/{token}.png"
    ]


def test_discard_ignores_a_missing_file(tmp_path: Path) -> None:
    files.discard(tmp_path / "incoming" / "absent.part")


def test_a_second_job_of_one_user_is_refused_at_once_and_another_user_is_not(
    settings: Any, tmp_path: Path
) -> None:
    settings.TRACKER_UPLOAD_LOCK_DIR = str(tmp_path)
    with user_worker_lock(1):
        with pytest.raises(UserBusy), user_worker_lock(1):
            pytest.fail("the second lock of the same user must not be taken")
        with user_worker_lock(2):
            pass
    with user_worker_lock(1):  # released after the block
        pass


def test_the_lock_is_released_when_the_job_raises(settings: Any, tmp_path: Path) -> None:
    settings.TRACKER_UPLOAD_LOCK_DIR = str(tmp_path)
    with pytest.raises(RuntimeError), user_worker_lock(7):
        raise RuntimeError("worker failed")
    with user_worker_lock(7):
        pass


@pytest.mark.parametrize(
    ("used", "size", "free", "allowed"),
    [
        (11_990_000_000 - 1, 10_000_000, 50_000_000_000, True),  # total 11,999,999,999
        (11_990_000_000, 10_000_000, 50_000_000_000, True),  # total exactly 12,000,000,000
        (11_990_000_001, 10_000_000, 50_000_000_000, False),  # total 12,000,000,001
        (12_874_901_888, 10_000_000, 50_000_000_000, False),  # 12 GiB is not 12 GB
        (0, 10_000_000, 10_000_000_001, True),
        (0, 10_000_000, 10_000_000_000, True),  # the floor itself is allowed
        (0, 10_000_000, 9_999_999_999, False),
        (0, 10_000_000, 9_900_000_000, False),
    ],
)
def test_quota_and_free_space_use_decimal_bytes(
    monkeypatch: pytest.MonkeyPatch, used: int, size: int, free: int, allowed: bool
) -> None:
    monkeypatch.setattr(quota, "used_bytes", lambda: used)
    monkeypatch.setattr(quota, "free_bytes", lambda: free)
    assert quota.allows(size) is allowed


def test_the_upload_view_is_not_wrapped_in_a_request_transaction_and_declares_its_policy() -> None:
    from django.urls import resolve

    match = resolve("/items/1/attachments")
    assert getattr(match.func, "_non_atomic_requests", set()) == {"default"}  # DC-015
    assert getattr(match.func, "policy_action", None) == "upload"  # SEC-023
    assert getattr(match.func, "csrf_exempt", False) is True  # the check runs inside the view


def test_the_handler_streams_the_chunks_to_an_unnamed_temporary_file_and_deletes_it(
    settings: Any, tmp_path: Path
) -> None:
    settings.TRACKER_UPLOAD_LOCK_DIR = str(tmp_path)
    data = padded(png(), 10_000_000)  # exactly the cap: accepted
    request, handler, _ = parsed({"file": SimpleUploadedFile("../../x.png", data)})
    assert not handler.too_large and handler.size == 10_000_000
    stored = request.FILES["file"]
    assert stored.name == "upload"  # the client's name is not used
    assert stored.read() == data  # the chunks went to the file and come back whole
    assert handler.spool is not None and not handler.spool.closed
    handler.close()
    assert handler.spool is None and stored.closed
    handler.close()  # idempotent
    assert not list(tmp_path.iterdir())  # nothing is left in the folder


def test_one_byte_over_the_cap_stops_the_stream_and_deletes_the_temporary_file(
    settings: Any, tmp_path: Path
) -> None:
    settings.TRACKER_UPLOAD_LOCK_DIR = str(tmp_path)
    request, handler, _ = parsed({"file": SimpleUploadedFile("a.png", padded(png(), 10_000_001))})
    assert handler.too_large and len(request.FILES) == 0
    assert handler.spool is None  # closed by the handler itself when it refused the chunk
    assert not list(tmp_path.iterdir())
