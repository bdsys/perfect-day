"""The file a person saves from the full-screen view (make_save_copy), and which way up
a cleaned picture is."""

from __future__ import annotations

import io

import pytest
from PIL import Image

from app.services.photos import make_save_copy, strip_location


def _sideways(fmt: str) -> bytes:
    """Stored 64x48 with Orientation 6: shown as 48x64."""
    exif = Image.Exif()
    exif[0x0112] = 6
    exif[0x010F] = "TestCam"
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (10, 120, 200)).save(buf, fmt, exif=exif.tobytes())
    return buf.getvalue()


@pytest.mark.parametrize("fmt", ["PNG", "WEBP", "AVIF"])
def test_a_cleaned_picture_stays_the_right_way_up(fmt):
    """Dropping the metadata drops the note saying "turn me", so the picture is turned."""
    out = Image.open(io.BytesIO(strip_location(_sideways(fmt), f"image/{fmt.lower()}")))
    assert out.format == fmt
    assert out.size == (48, 64)
    assert len(out.getexif()) == 0


def test_heic_becomes_jpeg_and_the_rest_keep_their_type():
    heic, mime = make_save_copy(_sideways("HEIF"), "image/heic")
    assert mime == "image/jpeg"
    assert Image.open(io.BytesIO(heic)).format == "JPEG"
    png, mime = make_save_copy(_sideways("PNG"), "image/png")
    assert mime == "image/png"
    assert Image.open(io.BytesIO(png)).format == "PNG"


def test_not_a_picture_is_refused():
    for mime in ("image/jpeg", "image/heic"):
        with pytest.raises(ValueError):
            make_save_copy(b"not a picture", mime)
