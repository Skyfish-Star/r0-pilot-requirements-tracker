"""INC-10 tests of the image worker's decode and re-encode step (MOD-008; SEC-036, SEC-038).


These need neither a database nor a socket: ``run_job`` is a pure function, so they run locally.
They back TC-133 and TC-318 (the stub worker of the upload tests runs this same function) and
the phase 5 cases TC-317 and TC-221; they map to no TC of their own. Every image is generated.
"""

from __future__ import annotations

import io
import os

import pytest
from PIL import Image, ImageCms, PngImagePlugin

from attachments_support import image_bytes, oversize_png
from imgworker import protocol
from imgworker.jobs import MAX_FRAMES, DecodeFailed, run_job

MARKER = b"SECRET-MARKER-4711"
EXPECTED_CODE = {"PNG": 1, "JPEG": 2, "WEBP": 3, "GIF": 4}


def reopen(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP", "GIF"])
def test_each_allowed_format_is_re_encoded_with_its_own_code_and_magic_number(fmt: str) -> None:
    code, output = run_job(image_bytes(fmt, (13, 7)))
    assert code == EXPECTED_CODE[fmt]
    assert protocol.has_magic(code, output)
    assert reopen(output).size == (13, 7)
    assert reopen(output).format == fmt


def _icc() -> bytes:
    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def _exif() -> bytes:
    exif = Image.Exif()
    exif[0x010E] = MARKER.decode()  # ImageDescription
    return exif.tobytes()


def _with_metadata(fmt: str) -> bytes:
    """An image of the format that carries an EXIF, ICC, comment or text entry with the marker."""
    output = io.BytesIO()
    image = Image.new("RGB", (9, 9))
    if fmt == "PNG":
        info = PngImagePlugin.PngInfo()
        info.add_text("Comment", MARKER.decode())
        info.add_itxt("Description", MARKER.decode())
        image.save(output, "PNG", pnginfo=info, icc_profile=_icc(), exif=_exif())
    elif fmt == "JPEG":
        image.save(output, "JPEG", exif=_exif(), icc_profile=_icc(), comment=MARKER)
    elif fmt == "WEBP":
        image.save(output, "WEBP", exif=_exif(), icc_profile=_icc())
    else:
        image.save(output, "GIF", comment=MARKER)
    return output.getvalue()


@pytest.mark.tc("TC-137")
@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP", "GIF"])
def test_metadata_is_dropped_from_every_format(fmt: str) -> None:
    source = _with_metadata(fmt)
    assert MARKER in source or fmt == "WEBP"  # the input really carries the marker
    _, output = run_job(source)
    assert MARKER not in output
    result = reopen(output)
    assert not result.getexif()
    for key in ("exif", "icc_profile", "comment", "text", "xmp", "Comment", "Description"):
        assert key not in result.info


def test_a_polyglot_file_loses_the_payload_after_the_image() -> None:
    payload = b"<script>alert(1)</script>"
    _, output = run_job(image_bytes("PNG") + payload)
    assert payload not in output and b"<script" not in output
    _, output = run_job(image_bytes("GIF") + payload)
    assert b"<script" not in output


@pytest.mark.tc("TC-137")
@pytest.mark.parametrize(
    "data",
    [
        b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n",
        b"<svg xmlns='http://www.w3.org/2000/svg' width='1' height='1'/>",
        b"<!DOCTYPE html><html><body>hello</body></html>",
        b"",
        b"\x00" * 64,
        b"GIF89a",
        image_bytes("PNG")[:40],  # truncated
    ],
    ids=["pdf", "svg", "html", "empty", "zeros", "gif header only", "truncated png"],
)
def test_anything_that_is_not_an_allowed_image_is_refused(data: bytes) -> None:
    with pytest.raises(DecodeFailed):
        run_job(data)


@pytest.mark.parametrize("fmt", ["BMP", "TIFF", "ICO"])
def test_a_real_image_of_a_format_outside_the_allowlist_is_refused(fmt: str) -> None:
    with pytest.raises(DecodeFailed):
        run_job(image_bytes(fmt, (16, 16)))


def test_the_type_comes_from_the_content_not_from_a_name() -> None:
    # A PNG is a PNG whatever it is called; there is no name argument at all.
    code, _ = run_job(image_bytes("PNG"))
    assert code == protocol.FORMAT_PNG


def test_pixel_limit_is_exactly_25_million() -> None:
    code, output = run_job(image_bytes("PNG", (5000, 5000), "1"))  # 25,000,000 pixels
    assert code == protocol.FORMAT_PNG and reopen(output).size == (5000, 5000)
    with pytest.raises(DecodeFailed):
        run_job(image_bytes("PNG", (25_000_001, 1), "1"))  # one pixel more
    with pytest.raises(DecodeFailed):
        run_job(oversize_png())  # 5,001 by 5,000, as TC-318 uses it


def _animated_gif(frames: int) -> bytes:
    images = [Image.new("RGB", (4, 4), (index % 256, index // 256, 0)) for index in range(frames)]
    output = io.BytesIO()
    images[0].save(output, "GIF", save_all=True, append_images=images[1:], duration=40, loop=0)
    return output.getvalue()


@pytest.mark.tc("TC-137")
def test_an_animation_keeps_every_frame_up_to_200_and_a_201st_is_refused() -> None:
    assert MAX_FRAMES == 200
    _, output = run_job(_animated_gif(3))
    assert getattr(reopen(output), "n_frames", 1) == 3
    _, output = run_job(_animated_gif(200))
    assert getattr(reopen(output), "n_frames", 1) == 200
    with pytest.raises(DecodeFailed):
        run_job(_animated_gif(201))


def test_an_animated_webp_and_an_animated_png_are_re_encoded_frame_by_frame() -> None:
    frames = [Image.new("RGB", (6, 6), (index * 40, 0, 0)) for index in range(3)]
    for fmt in ("WEBP", "PNG"):
        source = io.BytesIO()
        frames[0].save(source, fmt, save_all=True, append_images=frames[1:], duration=50, loop=0)
        code, output = run_job(source.getvalue())
        assert code == EXPECTED_CODE[fmt]
        assert getattr(reopen(output), "n_frames", 1) == 3


@pytest.mark.parametrize(
    ("fmt", "mode"),
    [
        ("PNG", "P"),
        ("PNG", "RGBA"),
        ("PNG", "LA"),
        ("PNG", "1"),
        ("PNG", "I;16"),
        ("JPEG", "L"),
        ("JPEG", "CMYK"),
        ("WEBP", "RGB"),
        ("GIF", "L"),
    ],
)
def test_other_colour_modes_are_stored_in_a_mode_of_the_format(fmt: str, mode: str) -> None:
    code, output = run_job(image_bytes(fmt, (5, 5), mode))
    assert code == EXPECTED_CODE[fmt]
    assert reopen(output).size == (5, 5)


def test_a_transparent_palette_png_keeps_its_transparency() -> None:
    image = Image.new("P", (4, 4), 0)
    image.putpalette([255, 0, 0, 0, 255, 0] + [0] * 762)
    source = io.BytesIO()
    image.save(source, "PNG", transparency=0)
    _, output = run_job(source.getvalue())
    result = reopen(output).convert("RGBA")
    assert result.getpixel((0, 0))[3] == 0


def test_the_reply_cap_of_the_protocol_is_enforced_for_the_output() -> None:
    # The worker never builds a reply the app would refuse: an output over 12,000,000 bytes is a
    # failure. Random pixels do not compress, so 2,100 x 2,100 RGB is about 13 MB as PNG.
    noise = Image.frombytes("RGB", (2100, 2100), os.urandom(2100 * 2100 * 3))
    source = io.BytesIO()
    noise.save(source, "PNG", compress_level=1)
    assert len(source.getvalue()) > protocol.MAX_REPLY
    with pytest.raises(DecodeFailed):
        run_job(source.getvalue())
