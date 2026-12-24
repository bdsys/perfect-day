"""GET /v1/photos/{id}/copy: the file behind the Save button.

Anyone who may see a photo may save it, and nobody else. What they get carries no
location, camera or time, whoever they are and whatever the original held.
"""

from __future__ import annotations

import io
import uuid

import pytest
from PIL import Image
from sqlalchemy import delete, select, update

from app.models import DiaryPermission, Entry, Photo, User
from tests.integration.photo_helpers import gps_heic_bytes, gps_of, upload_photo
from tests.integration.test_shared_photos import _register, _setup

SECRETS = (b"TestCam", b"GPSLatitude", b"2025:08:14", b"12 Elm St")
XMP = b"<x:xmpmeta><exif:GPSLatitude>47,36N</exif:GPSLatitude></x:xmpmeta>"


def _telltale(fmt: str) -> bytes:
    """A 64x48 picture stored sideways (Orientation 6) that says where, when and with what."""
    exif = Image.Exif()
    exif[0x0112] = 6
    exif[0x010F] = "TestCam"
    exif.get_ifd(0x8769)[0x9003] = "2025:08:14 13:45:00"
    gps = exif.get_ifd(0x8825)
    gps[1], gps[2] = "N", (47.0, 36.0, 0.0)
    gps[3], gps[4] = "W", (122.0, 18.0, 0.0)
    extra: dict = {} if fmt == "PNG" else {"xmp": XMP}
    if fmt == "JPEG":
        extra["comment"] = b"12 Elm St"
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 80, 40)).save(buf, fmt, exif=exif.tobytes(), **extra)
    return buf.getvalue()


def _upright_size(data: bytes) -> tuple[int, int]:
    from PIL import ImageOps

    return ImageOps.exif_transpose(Image.open(io.BytesIO(data))).size


def _assert_clean(data: bytes) -> None:
    img = Image.open(io.BytesIO(data))
    assert not gps_of(data)
    assert set(img.getexif()) <= {0x0112}  # at most which way up
    assert not dict(img.getexif().get_ifd(0x8769))
    for secret in SECRETS:
        assert secret not in data


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP", "AVIF"])
async def test_the_saved_copy_is_clean_for_everyone(client, db_session, fmt):
    body = _telltale(fmt)
    assert gps_of(body) and b"TestCam" in body  # the original really tells
    auth, pid, _ = await _setup(client, db_session, f"copy-{fmt.lower()}", True, body=body)
    for who in ("editor", "owner", "viewer"):  # the editor uploaded it
        r = await client.get(f"/v1/photos/{pid}/copy", headers=auth[who])
        assert r.status_code == 200, who
        assert r.headers["content-type"] == f"image/{fmt.lower()}"
        assert r.headers["cache-control"] == "private, no-store"
        _assert_clean(r.content)
        assert Image.open(io.BytesIO(r.content)).format == fmt
        assert _upright_size(r.content) == (48, 64)  # full size, and the right way up


@pytest.mark.parametrize("has_display_copy", [True, False])
async def test_heic_is_saved_as_a_clean_jpeg(client, db_session, has_display_copy):
    body = gps_heic_bytes()
    assert gps_of(body) and b"TestCam" in body
    auth, pid, _ = await _setup(
        client, db_session, f"copy-heic-{int(has_display_copy)}", True, body=body
    )
    if not has_display_copy:
        await db_session.execute(
            update(Photo).where(Photo.id == uuid.UUID(pid)).values(display_s3_key=None)
        )
        await db_session.commit()
    for who in ("editor", "owner", "viewer"):
        r = await client.get(f"/v1/photos/{pid}/copy", headers=auth[who])
        assert r.status_code == 200, who
        assert r.headers["content-type"] == "image/jpeg"
        assert Image.open(io.BytesIO(r.content)).format == "JPEG"
        assert _upright_size(r.content) == (32, 24)
        _assert_clean(r.content)


async def test_an_old_jpeg_copy_that_tells_is_cleaned_too(client, db_session, s3_client,
                                                          photos_bucket):
    """The stored JPEG of a HEIC is made clean today; saving doesn't rely on it always was."""
    from app.core.photo_crypto import PURPOSE_DISPLAY, encrypt_stream, unwrap_dek

    auth, pid, _ = await _setup(client, db_session, "copy-old", True, body=gps_heic_bytes())
    photo = (
        await db_session.execute(select(Photo).where(Photo.id == uuid.UUID(pid)))
    ).scalar_one()
    dek = unwrap_dek(photo.dek_ciphertext, photo.user_id)
    s3_client.put_object(
        Bucket=photos_bucket,
        Key=photo.display_s3_key,
        Body=encrypt_stream(_telltale("JPEG"), dek, PURPOSE_DISPLAY),
    )
    r = await client.get(f"/v1/photos/{pid}/copy", headers=auth["viewer"])
    assert r.status_code == 200
    _assert_clean(r.content)


async def test_only_people_who_may_see_it_may_save_it(client, db_session):
    auth, pid, _ = await _setup(client, db_session, "copy-who", True, body=_telltale("JPEG"))
    url = f"/v1/photos/{pid}/copy"
    stranger = await _register(client, "copy-stranger@example.com")
    assert (await client.get(url)).status_code == 401
    assert (await client.get(url, headers=stranger)).status_code == 404
    assert (await client.get(url, headers=auth["viewer"])).status_code == 200

    # Back to a draft: a viewer can't see it, so can't save it.
    await db_session.execute(update(Entry).values(status="draft"))
    await db_session.commit()
    assert (await client.get(url, headers=auth["viewer"])).status_code == 404
    assert (await client.get(url, headers=auth["owner"])).status_code == 200

    # Removed from the diary.
    await db_session.execute(update(Entry).values(status="published"))
    viewer = (
        await db_session.execute(select(User).where(User.email == "copy-who-viewer@example.com"))
    ).scalar_one()
    await db_session.execute(
        delete(DiaryPermission).where(DiaryPermission.user_id == viewer.id)
    )
    await db_session.commit()
    assert (await client.get(url, headers=auth["viewer"])).status_code == 404

    # Deleted by the person who added it.
    assert (await client.delete(f"/v1/photos/{pid}", headers=auth["editor"])).status_code == 204
    assert (await client.get(url, headers=auth["owner"])).status_code == 404


async def test_a_photo_that_cant_be_cleaned_is_refused_not_sent_as_it_is(
    client, db_session, monkeypatch
):
    from app.routers.v1 import photos as router

    h = await _register(client, "copy-broken@example.com")
    pid = await upload_photo(client, h, _telltale("JPEG"))

    def broken(data: bytes, mime: str) -> tuple[bytes, str]:
        raise ValueError("unreadable_image")

    monkeypatch.setattr(router, "make_save_copy", broken)
    r = await client.get(f"/v1/photos/{pid}/copy", headers=h)
    assert r.status_code == 409
    assert b"TestCam" not in r.content
