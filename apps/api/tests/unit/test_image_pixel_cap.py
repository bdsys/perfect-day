"""Tracker row 52: a small file that decodes to a huge image is refused from its header,
before anything decodes it. A 48 MP phone photo still fits."""

from __future__ import annotations

import io

import pytest
from PIL import Image

from app.services import photos


def _png(width: int, height: int) -> bytes:
    # Mode "1" keeps the test's own memory small; the file is a few kilobytes.
    buf = io.BytesIO()
    Image.new("1", (width, height)).save(buf, format="PNG")
    return buf.getvalue()


HUGE = (9000, 7000)  # 63 MP, over the 60 MP cap


def test_cap_is_above_a_48_megapixel_phone_photo():
    assert 8064 * 6048 <= photos.MAX_PIXELS == 60_000_000


def test_header_check_spots_a_huge_png_without_decoding():
    data = _png(*HUGE)
    assert len(data) < 200_000
    assert photos.too_many_pixels(data) is True
    assert photos.too_many_pixels(_png(4000, 3000)) is False


def _jpeg(width: int, height: int) -> bytes:
    buf = io.BytesIO()
    Image.new("L", (width, height)).save(buf, format="JPEG", quality=10)
    return buf.getvalue()


def test_a_big_phone_jpeg_is_not_refused(monkeypatch):
    """Review: a 108 or 200 MP phone JPEG uploaded fine before; JPEGs decode at a reduced
    scale where it matters, so like guest uploads they are not held to the 60 MP cap."""
    monkeypatch.setattr(photos, "MAX_PIXELS", 1_000)
    assert photos.too_many_pixels(_jpeg(100, 100)) is False


def test_past_pillows_bomb_limit_is_refused_not_an_error(monkeypatch):
    """Review: Image.open raises DecompressionBombError above 2 x MAX_IMAGE_PIXELS (about
    179 MP), which the header check treated as "not an image"; the upload then answered 500."""
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    assert photos.too_many_pixels(_jpeg(100, 100)) is True
    assert photos.too_many_pixels(_png(100, 100)) is True


def test_header_check_on_unreadable_bytes_is_false():
    # Not an image at all is someone else's refusal (detect_mime / the decoders).
    assert photos.too_many_pixels(b"not an image") is False


@pytest.mark.parametrize(
    "call",
    [
        lambda d: photos.strip_location(d, "image/png"),
        lambda d: photos.generate_thumbnail(d, "image/png"),
    ],
    ids=["strip_location", "generate_thumbnail"],
)
def test_decoders_refuse_a_huge_image(call):
    with pytest.raises(ValueError):
        call(_png(*HUGE))


def test_display_copy_refuses_a_huge_heic(monkeypatch):
    monkeypatch.setattr(photos, "too_many_pixels", lambda data: True)
    with pytest.raises(ValueError):
        photos.make_display_jpeg(b"\x00" * 64, "image/heic")


def test_exif_of_a_huge_image_is_not_read():
    assert photos.parse_exif(_png(*HUGE)) == {"taken_at": None, "lat": None, "lon": None}


def test_avatar_refuses_a_huge_image():
    from app.services.avatar import make_avatar_jpeg
    from app.services.photo_ingest import UnsupportedPhoto

    with pytest.raises(UnsupportedPhoto):
        make_avatar_jpeg(_png(*HUGE))


def test_avatar_upload_has_its_own_rate_limit():
    """Row 52: PUT /v1/auth/me/avatar decodes an image each time; 20 an hour is plenty
    for a person and bounds a script."""
    import app.routers.v1.profile  # noqa: F401  # registers the route's limit
    from app.middleware.rate_limit import AVATAR_UPLOAD_LIMIT, limiter

    assert AVATAR_UPLOAD_LIMIT == "20/hour"
    limits = limiter._route_limits.get("app.routers.v1.profile.put_avatar", [])
    assert [str(lim.limit) for lim in limits] == ["20 per 1 hour"]
