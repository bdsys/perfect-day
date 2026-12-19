"""Row 121: make_screen_jpeg, the phone-sized copy the Feed shows."""

from __future__ import annotations

from io import BytesIO

import pytest
from PIL import Image

from app.services.photos import make_screen_jpeg


def _jpeg(size: tuple[int, int], orientation: int | None = None, icc: bytes | None = None) -> bytes:
    exif = Image.Exif()
    if orientation:
        exif[0x0112] = orientation
    exif[0x010F] = "PhoneMaker"
    exif.get_ifd(0x8825)[1] = "N"
    out = BytesIO()
    kw = {"icc_profile": icc} if icc else {}
    Image.new("RGB", size, (200, 100, 50)).save(out, "JPEG", exif=exif.tobytes(), **kw)
    return out.getvalue()


def test_big_sideways_photo_comes_back_upright_small_and_clean():
    img = Image.open(BytesIO(make_screen_jpeg(_jpeg((4000, 3000), orientation=6))))
    assert img.format == "JPEG"
    assert img.size == (960, 1280)
    assert len(img.getexif()) == 0
    assert "exif" not in img.info


def test_small_photo_is_never_enlarged():
    img = Image.open(BytesIO(make_screen_jpeg(_jpeg((600, 400)))))
    assert img.size == (600, 400)


def test_colour_profile_is_kept():
    from PIL import ImageCms

    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    out = make_screen_jpeg(_jpeg((600, 400), icc=icc))
    assert Image.open(BytesIO(out)).info["icc_profile"] == icc


def test_png_with_transparency_works():
    buf = BytesIO()
    Image.new("RGBA", (50, 40), (10, 20, 30, 0)).save(buf, "PNG")
    assert Image.open(BytesIO(make_screen_jpeg(buf.getvalue()))).mode == "RGB"


def test_unreadable_is_a_value_error():
    with pytest.raises(ValueError):
        make_screen_jpeg(b"not a picture")


def test_waits_for_a_decode_slot(monkeypatch):
    """On the shared NUC only DECODE_SLOTS pictures decode at once; this is one of them."""
    from app.services import photos

    class Slot:
        used = 0

        def __enter__(self):
            Slot.used += 1

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(photos, "_decode_slots", Slot())
    make_screen_jpeg(_jpeg((60, 40)))
    assert Slot.used == 1
