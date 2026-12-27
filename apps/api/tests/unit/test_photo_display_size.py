"""The stored JPEG of a HEIC photo is small, the one a person saves is full size."""

import io

from PIL import Image

from app.services.photos import make_display_jpeg, make_save_copy


def _heic(size: tuple[int, int]) -> bytes:
    import pillow_heif

    pillow_heif.register_heif_opener()
    buf = io.BytesIO()
    Image.effect_noise(size, 40).convert("RGB").save(buf, format="HEIF", quality=50)
    return buf.getvalue()


def _size(jpeg: bytes | None) -> tuple[int, int]:
    assert jpeg is not None
    return Image.open(io.BytesIO(jpeg)).size


def test_a_large_photo_is_shown_smaller_and_saved_whole():
    heic = _heic((3200, 2400))
    assert _size(make_display_jpeg(heic, "image/heic")) == (2560, 1920)
    saved, mime = make_save_copy(heic, "image/heic")
    assert (_size(saved), mime) == ((3200, 2400), "image/jpeg")


def test_a_small_photo_is_never_enlarged():
    assert _size(make_display_jpeg(_heic((320, 240)), "image/heic")) == (320, 240)
