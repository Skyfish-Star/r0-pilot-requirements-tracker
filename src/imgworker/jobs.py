"""One decode and re-encode job (MOD-008, ADR-006 step 3, SEC-036, SEC-038, SEC-072).

``run_job`` is pure: bytes in, ``(format code, re-encoded bytes)`` out, or ``DecodeFailed``. It
takes the format from the decoded content (never from a name or a client type), allows PNG, JPEG,
WebP and GIF only, refuses more than 25,000,000 pixels (decompression-bomb warnings are errors)
and more than 200 frames, and writes every frame again into a new file without any metadata:
the ``info`` of each frame (EXIF, ICC profile, comments, text chunks, XMP) is dropped before the
encoder runs, and the encoders are given no metadata argument.

The CPU, memory, file-size and wall-clock limits are set by the server around this function
(``imgworker.server``); this module only decodes.
"""

from __future__ import annotations

import io
import warnings
from typing import Any, Final

from PIL import Image

from imgworker import protocol

MAX_PIXELS: Final = 25_000_000
MAX_FRAMES: Final = 200
QUALITY: Final = 90

Image.MAX_IMAGE_PIXELS = MAX_PIXELS

_FORMATS: Final = {
    "PNG": protocol.FORMAT_PNG,
    "JPEG": protocol.FORMAT_JPEG,
    "WEBP": protocol.FORMAT_WEBP,
    "GIF": protocol.FORMAT_GIF,
}
_PNG_KEEP_MODES: Final = frozenset({"1", "L", "LA", "RGB", "RGBA", "I;16"})


class DecodeFailed(Exception):  # noqa: N818 - a signal, not an error type
    """The upload is not an allowed image, or it exceeded a limit, or it cannot be re-encoded."""


def _target_mode(frame: Image.Image, format_name: str) -> str:
    """The mode the format stores; anything else is converted (alpha is kept where the format
    has it)."""
    transparent = "A" in frame.getbands() or "transparency" in frame.info
    if format_name == "GIF":
        return "RGBA"
    if format_name == "JPEG":
        return frame.mode if frame.mode in ("L", "RGB") else "RGB"
    if format_name == "PNG" and frame.mode in _PNG_KEEP_MODES and "transparency" not in frame.info:
        return frame.mode
    return "RGBA" if transparent else "RGB"


def _clean_frame(frame: Image.Image, format_name: str, *, own_copy: bool) -> Image.Image:
    """The frame in a mode its format can store, with an empty ``info`` (no metadata)."""
    target = _target_mode(frame, format_name)
    if frame.mode != target or "transparency" in frame.info:
        clean = frame.convert(target)
    elif own_copy:
        clean = frame.copy()
    else:
        clean = frame
    clean.info = {}
    return clean


def run_job(data: bytes) -> tuple[int, bytes]:
    """Decode ``data`` and return the format code and the re-encoded bytes."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            return _re_encode(data)
    except DecodeFailed:
        raise
    except Exception as error:
        # Any decoder error, limit or memory failure is a refused file, never a crash of the
        # parent (a bomb error, a truncated file, an unknown format, MemoryError).
        raise DecodeFailed from error


def _re_encode(data: bytes) -> tuple[int, bytes]:
    if not data:
        raise DecodeFailed
    output = io.BytesIO()
    with Image.open(io.BytesIO(data), formats=list(_FORMATS)) as image:
        format_name = image.format
        if format_name not in _FORMATS:
            raise DecodeFailed
        width, height = image.size
        if width < 1 or height < 1 or width * height > MAX_PIXELS:
            raise DecodeFailed
        count = int(getattr(image, "n_frames", 1))
        if count < 1 or count > MAX_FRAMES:
            raise DecodeFailed
        durations: list[int] = []
        frames: list[Image.Image] = []
        loop = image.info.get("loop") if count > 1 else None
        for index in range(count):
            image.seek(index)
            image.load()
            durations.append(int(image.info.get("duration", 100)))
            frames.append(_clean_frame(image, format_name, own_copy=count > 1))
        options: dict[str, Any] = {}
        if format_name in ("JPEG", "WEBP"):
            options["quality"] = QUALITY
        if count > 1:
            options.update(save_all=True, append_images=frames[1:], duration=durations)
            if loop is not None:
                options["loop"] = int(loop)
            if format_name == "GIF":
                options["disposal"] = 2
        frames[0].save(output, format=format_name, **options)
    result = output.getvalue()
    if not result or len(result) > protocol.MAX_REPLY:
        raise DecodeFailed
    return _FORMATS[format_name], result
