"""Shared helpers of the INC-10 attachment tests: generated images, the worker stub, file trees.

Every image and every value is generated; nothing here is real data. The worker stub replaces
``attachments.imgclient.process`` in the tests that need a worker: it decodes with the real job
function (``imgworker.jobs.run_job``) in the test process and can be blocked at the point where
the app waits for the worker, or held at a barrier. These hooks exist in test code only; no
production setting switches them on.
"""

from __future__ import annotations

import io
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test.client import FakePayload
from PIL import Image

from accounts.models import User
from attachments import files, imgclient
from attachments.models import Attachment
from imgworker import jobs
from items.models import Item


def image_bytes(
    fmt: str = "PNG", size: tuple[int, int] = (8, 8), mode: str = "RGB", **save: Any
) -> bytes:
    """A small valid image of the format."""
    output = io.BytesIO()
    Image.new(mode, size, color=1 if mode == "1" else None).save(output, format=fmt, **save)
    return output.getvalue()


def png() -> bytes:
    return image_bytes("PNG")


def padded(data: bytes, size: int) -> bytes:
    """``data`` followed by zero bytes up to exactly ``size`` bytes (a PNG ignores them)."""
    assert len(data) <= size
    return data + b"\x00" * (size - len(data))


def oversize_png() -> bytes:
    """A valid 5,001 by 5,000 pixel PNG: 25,005,000 pixels, over the limit of 25,000,000."""
    return image_bytes("PNG", (5001, 5000), "1")


def upload(
    client: Any,
    item: Item,
    data: bytes,
    *,
    name: str = "screenshot.png",
    content_type: str = "image/png",
    htmx: bool = False,
    field: str = "file",
    **extra: Any,
) -> Any:
    """POST API-018 with one file part."""
    if htmx:
        extra["HTTP_HX_REQUEST"] = "true"
    part = SimpleUploadedFile(name, data, content_type)
    return client.post(f"/items/{item.pk}/attachments", {field: part}, **extra)


def add_attachments(item: Item, user: User, count: int) -> list[Attachment]:
    """Rows of not-removed attachments (no files): the count and the quota read only the rows."""
    return [
        Attachment.objects.create(
            item_id=item.pk,
            uuid=uuid.uuid4(),
            format_code=1,
            size_bytes=1000,
            uploaded_by_id=user.pk,
        )
        for _ in range(count)
    ]


FORMAT_NAMES = {1: "PNG", 2: "JPEG", 3: "WEBP", 4: "GIF"}


def stored(
    item: Item, user: User, *, format_code: int = 1, data: bytes | None = None
) -> tuple[Attachment, bytes]:
    """A not-removed attachment with its file in the attachment root; returns the row and bytes."""
    payload = data if data is not None else image_bytes(FORMAT_NAMES[format_code])
    token = uuid.uuid4()
    row = Attachment.objects.create(
        item_id=item.pk,
        uuid=token,
        format_code=format_code,
        size_bytes=len(payload),
        uploaded_by_id=user.pk,
    )
    path = files.final_path(token, format_code)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return row, payload


def files_under(root: Path) -> list[str]:
    """Every file below ``root``, as sorted relative paths with forward slashes."""
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())


class CountingPayload(FakePayload):  # type: ignore[misc]
    """A request body that counts how many bytes and how many reads the server asked for."""

    def __init__(self, content: bytes) -> None:
        super().__init__(content)
        self.read_bytes = 0
        self.reads = 0

    def read(self, size: int = -1) -> bytes:
        data: bytes = super().read(size)
        self.reads += 1
        self.read_bytes += len(data)
        return data


class WorkerStub:
    """Stands in for ``imgclient.process``.

    ``release`` is set at the start, so a decode runs at once. ``block()`` clears it: the next
    decode sets ``entered`` and waits inside the call (where the real client waits for the worker)
    until ``release`` is set. ``barrier`` makes every decode wait until that many have arrived.
    """

    def __init__(self) -> None:
        self.calls = 0
        self.entered = threading.Event()
        self.release = threading.Event()
        self.release.set()
        self.barrier: threading.Barrier | None = None
        self.in_transaction: list[bool] = []

    def block(self) -> None:
        self.entered.clear()
        self.release.clear()

    def __call__(self, data: bytes) -> imgclient.Processed:
        # The worker is called with no transaction open and so no item lock held (DC-002).
        self.in_transaction.append(bool(connection.in_atomic_block))
        self.calls += 1
        self.entered.set()
        if self.barrier is not None:
            self.barrier.wait(timeout=20)
        if not self.release.wait(timeout=30):
            raise imgclient.WorkerDown
        try:
            code, output = jobs.run_job(data)
        except jobs.DecodeFailed:
            raise imgclient.DecodeFailed from None
        return imgclient.Processed(format_code=code, data=output)


class Background:
    """Run ``function`` in a thread with its own database connection; ``result()`` joins it."""

    def __init__(self, function: Any) -> None:
        self._value: Any = None
        self._error: BaseException | None = None
        self._done = threading.Event()

        def work() -> None:
            from django.db import connections

            try:
                self._value = function()
            except BaseException as error:
                self._error = error
            finally:
                connections.close_all()
                self._done.set()

        self._thread = threading.Thread(target=work)
        self._thread.start()

    def wait_for(self, event: threading.Event, timeout: float = 30) -> None:
        """Wait until ``event`` is set; if the thread ends first, raise its real error at once."""
        deadline = time.monotonic() + timeout
        while not event.wait(0.05):
            if self._done.is_set() and not event.is_set():
                if self._error is not None:
                    raise self._error
                raise AssertionError("the background run ended before it reached the event")
            if time.monotonic() > deadline:
                raise AssertionError("the background run did not reach the event in time")

    def result(self, timeout: float = 60) -> Any:
        self._thread.join(timeout)
        assert not self._thread.is_alive(), "the background request did not finish"
        if self._error is not None:
            raise self._error
        return self._value
