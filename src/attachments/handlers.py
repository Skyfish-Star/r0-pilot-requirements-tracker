"""The upload handler of API-018: one file part, held in memory, counted while it is read.

Django parses a multipart body in the CSRF check or at the first access to ``request.FILES``. This
handler replaces the default ones for the upload request only (the view sets
``request.upload_handlers`` before anything reads the body). It enforces the cap of 10,000,000
bytes while the body streams in (SEC-037, REQ-060): the first byte over the cap stops the parse and
the rest of the body is not read, so a large body costs at most the cap in memory. A second file
part, or a part under another field name, is skipped and flagged, so the view answers 400.

The client's file name and content type are kept by Django on the uploaded object but nothing in
this module or its callers uses them (SEC-036, SEC-040).
"""

from __future__ import annotations

import io
from typing import Any, Final

from django.core.files.uploadedfile import InMemoryUploadedFile
from django.core.files.uploadhandler import FileUploadHandler, SkipFile, StopUpload

MAX_UPLOAD_BYTES: Final = 10_000_000
FIELD_NAME: Final = "file"


class CappedUploadHandler(FileUploadHandler):
    """Collect the one file part up to ``MAX_UPLOAD_BYTES``; flag anything else."""

    def __init__(self, request: Any = None) -> None:
        super().__init__(request)
        self.buffer = io.BytesIO()
        self.size = 0
        self.parts = 0
        self.too_large = False
        self.rejected = False

    def new_file(self, field_name: str, *args: Any, **kwargs: Any) -> None:
        super().new_file(field_name, *args, **kwargs)
        self.parts += 1
        if self.parts > 1 or field_name != FIELD_NAME:
            self.rejected = True
            raise SkipFile

    def receive_data_chunk(self, raw_data: bytes, start: int) -> None:
        self.size += len(raw_data)
        if self.size > MAX_UPLOAD_BYTES:
            self.too_large = True
            self.buffer = io.BytesIO()  # drop what was collected
            raise StopUpload(connection_reset=True)
        self.buffer.write(raw_data)

    def file_complete(self, file_size: int) -> InMemoryUploadedFile:
        self.buffer.seek(0)
        return InMemoryUploadedFile(
            self.buffer,
            self.field_name,
            self.file_name,
            self.content_type,
            file_size,
            self.charset,
            self.content_type_extra,
        )
