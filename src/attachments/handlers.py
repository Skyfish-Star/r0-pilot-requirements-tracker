"""The upload handler of API-018: one file part, streamed to a temporary file, counted on the way.

Django parses a multipart body in the CSRF check or at the first access to ``request.FILES``. This
handler replaces the default ones for the upload request only (the view sets
``request.upload_handlers`` before anything reads the body). It enforces the cap of 10,000,000
bytes while the body streams in (SEC-037, REQ-060): the first byte over the cap stops the parse and
the rest of the body is not read, so a large body costs at most the cap on disk and no
memory. A second file
part, or a part under another field name, is skipped and flagged, so the view answers 400.

The client's file name and content type are kept by Django on the uploaded object but nothing in
this module or its callers uses them (SEC-036, SEC-040).
"""

from __future__ import annotations

import tempfile
from typing import IO, Any, Final

from django.conf import settings
from django.core.files.uploadedfile import UploadedFile
from django.core.files.uploadhandler import FileUploadHandler, SkipFile, StopUpload

MAX_UPLOAD_BYTES: Final = 10_000_000
FIELD_NAME: Final = "file"
# The name the uploaded object carries inside the app. The client's file name is never used.
INTERNAL_NAME: Final = "upload"


def _temporary_directory() -> str | None:
    """The upload lock directory when settings name one, else the system temporary directory."""
    configured = getattr(settings, "TRACKER_UPLOAD_LOCK_DIR", "")
    return str(configured) if configured else None


class CappedUploadHandler(FileUploadHandler):
    """Stream the one file part to a temporary file up to ``MAX_UPLOAD_BYTES``; flag the rest.

    The temporary file has no name (``tempfile.TemporaryFile``: mode 0600, removed by the system
    when it is closed, or at once on Linux), so no client value can reach a path. The view calls
    ``close()`` on every path; Django also closes it when the request ends.
    """

    def __init__(self, request: Any = None) -> None:
        super().__init__(request)
        self.spool: IO[bytes] | None = None
        self.size = 0
        self.parts = 0
        self.too_large = False
        self.rejected = False

    def close(self) -> None:
        """Delete the temporary file (idempotent)."""
        if self.spool is not None:
            self.spool.close()
            self.spool = None

    def new_file(self, field_name: str, *args: Any, **kwargs: Any) -> None:
        super().new_file(field_name, *args, **kwargs)
        self.parts += 1
        if self.parts > 1 or field_name != FIELD_NAME:
            self.rejected = True
            raise SkipFile
        self.spool = tempfile.TemporaryFile(dir=_temporary_directory())  # noqa: SIM115

    def receive_data_chunk(self, raw_data: bytes, start: int) -> None:
        self.size += len(raw_data)
        if self.size > MAX_UPLOAD_BYTES or self.spool is None:
            self.too_large = True
            self.close()  # drop what was collected
            raise StopUpload(connection_reset=True)
        self.spool.write(raw_data)

    def file_complete(self, file_size: int) -> UploadedFile | None:
        if self.spool is None:
            return None
        self.spool.seek(0)
        return UploadedFile(
            file=self.spool,
            name=INTERNAL_NAME,
            content_type=self.content_type,
            size=file_size,
            charset=self.charset,
            content_type_extra=self.content_type_extra,
        )
