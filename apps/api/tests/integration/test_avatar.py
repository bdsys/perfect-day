"""Profile photo: stored like entry photos (no metadata, encrypted), served to its owner only."""

from __future__ import annotations

import asyncio
import io
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from PIL import Image
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User, UserAvatar
from tests.integration.photo_helpers import (
    gps_heic_bytes,
    gps_of,
    jpeg_with_exif,
    register_and_login,
)

ME = "/v1/auth/me"
AVATAR = "/v1/auth/me/avatar"


async def _put(client: AsyncClient, headers: dict[str, str], body: bytes):
    return await client.put(AVATAR, content=body, headers={**headers, "Content-Type": "image/jpeg"})


async def _kept(db_session: AsyncSession, user_id: str) -> list[tuple[str, object]]:
    """(s3_key, missing_since) of every kept-picture row, oldest first."""
    db_session.expire_all()
    rows = await db_session.execute(
        select(UserAvatar.s3_key, UserAvatar.missing_since)
        .where(UserAvatar.user_id == user_id)
        .order_by(UserAvatar.created_at)
    )
    return [(k, m) for k, m in rows.all()]


async def _row(db_session: AsyncSession, user_id: str) -> User:
    db_session.expire_all()
    return (await db_session.execute(select(User).where(User.id == user_id))).scalar_one()


def _keys(s3_client, bucket: str, prefix: str) -> set[str]:
    listed = s3_client.list_objects_v2(Bucket=bucket, Prefix=prefix).get("Contents", [])
    return {o["Key"] for o in listed}


async def test_upload_stores_encrypted_256_square(
    client: AsyncClient, db_session: AsyncSession, s3_client, photos_bucket
) -> None:
    h = await register_and_login(client, "avatar-up@example.com")
    user_id = (await client.get(ME, headers=h)).json()["id"]

    r = await _put(client, h, jpeg_with_exif())
    assert r.status_code == 200, r.text
    assert r.json()["avatar"] == {"kind": "photo"}

    row = await _row(db_session, user_id)
    assert row.avatar_s3_key is not None
    assert row.avatar_s3_key.startswith(f"{user_id}/avatar/")
    assert row.avatar_s3_key.endswith(".jpg")
    assert row.avatar_dek_ciphertext is not None
    assert row.avatar_icon is None
    raw = s3_client.get_object(Bucket=photos_bucket, Key=row.avatar_s3_key)["Body"].read()
    assert raw[:4] == b"PD02"

    g = await client.get(AVATAR, headers=h)
    assert g.status_code == 200
    assert g.headers["content-type"] == "image/jpeg"
    assert g.headers["cache-control"] == "private, no-store"
    img = Image.open(io.BytesIO(g.content))
    assert img.format == "JPEG"
    assert img.size == (256, 256)


async def test_served_copy_has_no_gps(client: AsyncClient) -> None:
    h = await register_and_login(client, "avatar-gps@example.com")
    body = jpeg_with_exif(lat=47.6062, lon=-122.3321)
    assert gps_of(body)  # the upload really carries GPS
    assert (await _put(client, h, body)).status_code == 200

    g = await client.get(AVATAR, headers=h)
    assert gps_of(g.content) == {}
    assert len(Image.open(io.BytesIO(g.content)).getexif()) == 0  # no metadata at all


async def test_heic_upload_works(client: AsyncClient) -> None:
    h = await register_and_login(client, "avatar-heic@example.com")
    body = gps_heic_bytes()
    assert gps_of(body)
    r = await client.put(AVATAR, content=body, headers={**h, "Content-Type": "image/heic"})
    assert r.status_code == 200, r.text

    g = await client.get(AVATAR, headers=h)
    img = Image.open(io.BytesIO(g.content))
    assert img.format == "JPEG"
    assert img.size == (256, 256)
    assert gps_of(g.content) == {}


async def test_exif_orientation_applied_and_centre_cropped(client: AsyncClient) -> None:
    # 40 x 20: left half red, right half blue, tagged "rotate 90° clockwise". Upright it is
    # 20 x 40 with red on top; the centre square is then red over blue.
    src = Image.new("RGB", (40, 20), (255, 0, 0))
    src.paste((0, 0, 255), (20, 0, 40, 20))
    exif = Image.Exif()
    exif[0x0112] = 6
    buf = io.BytesIO()
    src.save(buf, format="JPEG", quality=95, exif=exif.tobytes())

    h = await register_and_login(client, "avatar-rotate@example.com")
    assert (await _put(client, h, buf.getvalue())).status_code == 200
    img = Image.open(io.BytesIO((await client.get(AVATAR, headers=h)).content)).convert("RGB")
    top_right = img.getpixel((200, 30))
    bottom_left = img.getpixel((64, 226))
    assert top_right[0] > 200 and top_right[2] < 60, top_right  # red
    assert bottom_left[2] > 200 and bottom_left[0] < 60, bottom_left  # blue


@pytest.mark.parametrize("body", [b"not an image", b"\xff\xd8\xff\xe0" + b"\x00" * 40])
async def test_bad_upload_is_415(
    client: AsyncClient, db_session: AsyncSession, body: bytes
) -> None:
    h = await register_and_login(client, f"avatar-bad-{len(body)}@example.com")
    user_id = (await client.get(ME, headers=h)).json()["id"]
    assert (await _put(client, h, jpeg_with_exif())).status_code == 200
    before = (await _row(db_session, user_id)).avatar_s3_key

    r = await _put(client, h, body)
    assert r.status_code == 415
    assert r.json()["error"]["message"] == "unsupported_mime"
    assert (await _row(db_session, user_id)).avatar_s3_key == before
    assert (await client.get(ME, headers=h)).json()["avatar"] == {"kind": "photo"}


async def test_oversize_upload_is_413(client: AsyncClient, monkeypatch) -> None:
    import app.routers.v1.photos as photos_router

    monkeypatch.setattr(photos_router, "MAX_BYTES", 10)
    h = await register_and_login(client, "avatar-big@example.com")
    r = await _put(client, h, jpeg_with_exif())
    assert r.status_code == 413
    assert r.json()["error"]["message"] == "size_exceeds_limit"


async def test_replace_keeps_previous_picture(
    client: AsyncClient, db_session: AsyncSession, s3_client, photos_bucket
) -> None:
    h = await register_and_login(client, "avatar-replace@example.com")
    user_id = (await client.get(ME, headers=h)).json()["id"]
    assert (await _put(client, h, jpeg_with_exif())).status_code == 200
    first = (await _row(db_session, user_id)).avatar_s3_key

    assert (await _put(client, h, jpeg_with_exif())).status_code == 200
    second = (await _row(db_session, user_id)).avatar_s3_key
    assert second != first
    assert _keys(s3_client, photos_bucket, f"{user_id}/avatar/") == {first, second}
    assert {k for k, _ in await _kept(db_session, user_id)} == {first, second}


async def test_choosing_icon_keeps_pictures(
    client: AsyncClient, db_session: AsyncSession, s3_client, photos_bucket
) -> None:
    h = await register_and_login(client, "avatar-icon@example.com")
    user_id = (await client.get(ME, headers=h)).json()["id"]
    assert (await _put(client, h, jpeg_with_exif())).status_code == 200
    key = (await _row(db_session, user_id)).avatar_s3_key

    r = await client.patch(ME, json={"avatar_icon": "cat"}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["avatar"] == {"kind": "icon", "name": "cat"}
    assert _keys(s3_client, photos_bucket, f"{user_id}/avatar/") == {key}
    assert [k for k, _ in await _kept(db_session, user_id)] == [key]
    row = await _row(db_session, user_id)
    assert row.avatar_s3_key is None and row.avatar_dek_ciphertext is None
    assert (await client.get(AVATAR, headers=h)).status_code == 404


async def test_use_initial_keeps_pictures(
    client: AsyncClient, db_session: AsyncSession, s3_client, photos_bucket
) -> None:
    h = await register_and_login(client, "avatar-del@example.com")
    user_id = (await client.get(ME, headers=h)).json()["id"]
    assert (await _put(client, h, jpeg_with_exif())).status_code == 200
    key = (await _row(db_session, user_id)).avatar_s3_key

    r = await client.delete(AVATAR, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["avatar"] == {"kind": "initial"}
    assert _keys(s3_client, photos_bucket, f"{user_id}/avatar/") == {key}
    assert [k for k, _ in await _kept(db_session, user_id)] == [key]
    row = await _row(db_session, user_id)
    assert row.avatar_s3_key is None and row.avatar_dek_ciphertext is None
    assert (await client.get(AVATAR, headers=h)).status_code == 404


async def test_avatar_is_owner_only(client: AsyncClient) -> None:
    a = await register_and_login(client, "avatar-owner-a@example.com")
    b = await register_and_login(client, "avatar-owner-b@example.com")
    assert (await _put(client, a, jpeg_with_exif())).status_code == 200

    r = await client.get(AVATAR, headers=b)
    assert r.status_code == 404
    assert (await client.get(AVATAR)).status_code == 401


async def test_get_without_avatar_is_404(client: AsyncClient) -> None:
    h = await register_and_login(client, "avatar-none@example.com")
    r = await client.get(AVATAR, headers=h)
    assert r.status_code == 404
    assert r.json()["error"]["message"] == "not_found"


async def test_avatar_routes_need_active_account(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    h = await register_and_login(client, "avatar-pending@example.com")
    assert (await _put(client, h, jpeg_with_exif())).status_code == 200
    now = datetime.now(tz=UTC)
    await db_session.execute(
        update(User)
        .where(User.email == "avatar-pending@example.com")
        .values(deleted_at=now, hard_delete_after=now + timedelta(days=7))
    )
    await db_session.commit()
    for r in (
        await client.get(AVATAR, headers=h),
        await _put(client, h, jpeg_with_exif()),
        await client.delete(AVATAR, headers=h),
    ):
        assert r.status_code == 403
        assert r.json()["error"]["message"] == "account_pending_deletion"


def test_decompression_bomb_is_unsupported(monkeypatch) -> None:
    from app.services.avatar import make_avatar_jpeg
    from app.services.photo_ingest import UnsupportedPhoto

    buf = io.BytesIO()
    Image.new("RGB", (64, 64)).save(buf, format="PNG")
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)  # 4096 px is > 2x: an error, not a warning
    with pytest.raises(UnsupportedPhoto):
        make_avatar_jpeg(buf.getvalue())


async def test_huge_image_in_a_small_file_is_415(client: AsyncClient) -> None:
    """Tracker row 52: refused from the header, before any decode."""
    buf = io.BytesIO()
    Image.new("1", (9000, 7000)).save(buf, format="PNG")
    h = await register_and_login(client, "avatar-huge@example.com")
    r = await client.put(AVATAR, content=buf.getvalue(), headers={**h, "Content-Type": "image/png"})
    assert r.status_code == 415
    assert (await client.get(ME, headers=h)).json()["avatar"] != {"kind": "photo"}


# --- Row 94: is a kept picture's file gone? -----------------------------------------


async def test_avatar_object_gone_true_for_missing_key(client: AsyncClient) -> None:
    from app.services.avatar import avatar_object_gone

    assert avatar_object_gone(f"{uuid.uuid4()}/avatar/never.jpg") is True


async def test_avatar_object_gone_false_for_stored_key(client: AsyncClient) -> None:
    from app.services.avatar import avatar_object_gone, make_avatar_jpeg, store_avatar

    key, _ = store_avatar(uuid.uuid4(), make_avatar_jpeg(jpeg_with_exif()))
    assert avatar_object_gone(key) is False


def test_avatar_object_gone_raises_on_other_errors(monkeypatch) -> None:
    from botocore.exceptions import ClientError

    import app.core.dependencies as deps
    from app.services.avatar import avatar_object_gone

    class Down:
        def head_object(self, **kw):
            raise ClientError({"Error": {"Code": "503", "Message": "Slow Down"}}, "HeadObject")

    monkeypatch.setattr(deps, "get_s3_quick", lambda: Down())
    with pytest.raises(ClientError):
        avatar_object_gone("x/avatar/y.jpg")


# --- Row 94: kept pictures --------------------------------------------------------

AVATARS = "/v1/auth/me/avatars"


async def _two(client: AsyncClient, db_session: AsyncSession, email: str):
    """A user with pictures A (older) then B (in use). Returns (headers, user_id, A, B),
    A and B each (row id, s3_key)."""
    h = await register_and_login(client, email)
    user_id = (await client.get(ME, headers=h)).json()["id"]
    assert (await _put(client, h, jpeg_with_exif())).status_code == 200
    assert (await _put(client, h, jpeg_with_exif())).status_code == 200
    listed = (await client.get(AVATARS, headers=h)).json()
    db_session.expire_all()
    rows = {
        str(i): k
        for i, k in (
            await db_session.execute(
                select(UserAvatar.id, UserAvatar.s3_key).where(UserAvatar.user_id == user_id)
            )
        ).all()
    }
    b, a = listed[0]["id"], listed[1]["id"]
    return h, user_id, (a, rows[a]), (b, rows[b])


async def _set_missing(db_session: AsyncSession, row_id: str, days_ago: float) -> None:
    await db_session.execute(
        update(UserAvatar)
        .where(UserAvatar.id == row_id)
        .values(missing_since=datetime.now(UTC) - timedelta(days=days_ago))
    )
    await db_session.commit()


async def test_list_newest_first_with_in_use(client: AsyncClient, db_session) -> None:
    h, _, (a, _ka), (b, _kb) = await _two(client, db_session, "kept-list@example.com")
    r = await client.get(AVATARS, headers=h)
    assert r.status_code == 200
    body = r.json()
    assert [x["id"] for x in body] == [b, a]
    assert [x["in_use"] for x in body] == [True, False]
    assert set(body[0]) == {"id", "created_at", "in_use"}
    assert "avatar/" not in r.text


async def test_use_switches_without_upload(
    client: AsyncClient, db_session, s3_client, photos_bucket
) -> None:
    h, user_id, (a, ka), _ = await _two(client, db_session, "kept-use@example.com")
    before = _keys(s3_client, photos_bucket, f"{user_id}/avatar/")
    r = await client.put(f"{AVATARS}/{a}/use", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["avatar"]["kind"] == "photo"
    assert (await _row(db_session, user_id)).avatar_s3_key == ka
    assert _keys(s3_client, photos_bucket, f"{user_id}/avatar/") == before
    assert (await client.put(f"{AVATARS}/{a}/use", headers=h)).status_code == 200
    assert (await _row(db_session, user_id)).avatar_s3_key == ka
    listed = (await client.get(AVATARS, headers=h)).json()
    assert [x["in_use"] for x in listed if x["id"] == a] == [True]


async def test_use_from_icon_clears_icon(client: AsyncClient, db_session) -> None:
    h, user_id, (a, ka), _ = await _two(client, db_session, "kept-use-icon@example.com")
    assert (await client.patch(ME, json={"avatar_icon": "cat"}, headers=h)).status_code == 200
    r = await client.put(f"{AVATARS}/{a}/use", headers=h)
    assert r.status_code == 200
    row = await _row(db_session, user_id)
    assert row.avatar_icon is None and row.avatar_s3_key == ka


async def test_kept_image_is_jpeg_owner_only(client: AsyncClient, db_session) -> None:
    h, _, (a, _ka), _ = await _two(client, db_session, "kept-img@example.com")
    r = await client.get(f"{AVATARS}/{a}", headers=h)
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    assert r.headers["cache-control"] == "private, no-store"
    assert r.content[:2] == b"\xff\xd8"
    other = await register_and_login(client, "kept-img-other@example.com")
    assert (await client.get(f"{AVATARS}/{a}", headers=other)).status_code == 404
    assert (await client.put(f"{AVATARS}/{a}/use", headers=other)).status_code == 404
    assert (await client.delete(f"{AVATARS}/{a}", headers=other)).status_code == 404
    assert (await client.get(f"{AVATARS}/{uuid.uuid4()}", headers=h)).status_code == 404
    assert (await client.get(AVATARS)).status_code == 401


async def test_sixth_upload_is_409_and_stores_nothing(
    client: AsyncClient, db_session, s3_client, photos_bucket
) -> None:
    h = await register_and_login(client, "kept-limit@example.com")
    user_id = (await client.get(ME, headers=h)).json()["id"]
    for _ in range(5):
        assert (await _put(client, h, jpeg_with_exif())).status_code == 200
    before = _keys(s3_client, photos_bucket, f"{user_id}/avatar/")
    r = await _put(client, h, jpeg_with_exif())
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == {"code": "avatar_limit", "details": {"limit": 5}}
    assert _keys(s3_client, photos_bucket, f"{user_id}/avatar/") == before
    assert len(await _kept(db_session, user_id)) == 5


async def test_two_uploads_at_four_one_wins(
    client: AsyncClient, db_session, s3_client, photos_bucket
) -> None:
    h = await register_and_login(client, "kept-race@example.com")
    user_id = (await client.get(ME, headers=h)).json()["id"]
    for _ in range(4):
        assert (await _put(client, h, jpeg_with_exif())).status_code == 200
    r1, r2 = await asyncio.gather(
        _put(client, h, jpeg_with_exif()), _put(client, h, jpeg_with_exif())
    )
    assert sorted([r1.status_code, r2.status_code]) == [200, 409]
    kept = await _kept(db_session, user_id)
    assert len(kept) == 5
    assert _keys(s3_client, photos_bucket, f"{user_id}/avatar/") == {k for k, _ in kept}


async def test_hidden_rows_do_not_count_toward_limit(client: AsyncClient, db_session) -> None:
    h = await register_and_login(client, "kept-hidden-limit@example.com")
    for _ in range(5):
        assert (await _put(client, h, jpeg_with_exif())).status_code == 200
    oldest = (await client.get(AVATARS, headers=h)).json()[-1]["id"]
    await _set_missing(db_session, oldest, 1)
    assert (await _put(client, h, jpeg_with_exif())).status_code == 200


async def test_delete_removes_object_then_row(
    client: AsyncClient, db_session, s3_client, photos_bucket
) -> None:
    h, user_id, (a, _ka), (_b, kb) = await _two(client, db_session, "kept-del@example.com")
    r = await client.delete(f"{AVATARS}/{a}", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["avatar"]["kind"] == "photo"
    assert _keys(s3_client, photos_bucket, f"{user_id}/avatar/") == {kb}
    assert [k for k, _ in await _kept(db_session, user_id)] == [kb]
    assert (await _row(db_session, user_id)).avatar_s3_key == kb


async def test_delete_in_use_goes_to_initial(
    client: AsyncClient, db_session, s3_client, photos_bucket
) -> None:
    h, user_id, (_a, ka), (b, _kb) = await _two(client, db_session, "kept-del-use@example.com")
    r = await client.delete(f"{AVATARS}/{b}", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["avatar"] == {"kind": "initial"}
    row = await _row(db_session, user_id)
    assert row.avatar_s3_key is None and row.avatar_dek_ciphertext is None
    assert _keys(s3_client, photos_bucket, f"{user_id}/avatar/") == {ka}


async def test_delete_storage_refusing_is_503_and_keeps_row(
    client: AsyncClient, db_session, monkeypatch
) -> None:
    import app.routers.v1.profile as profile_router

    h, user_id, (a, ka), (_b, kb) = await _two(client, db_session, "kept-del-503@example.com")

    def boom(key: str) -> None:
        raise RuntimeError("storage down")

    monkeypatch.setattr(profile_router, "delete_object", boom)
    r = await client.delete(f"{AVATARS}/{a}", headers=h)
    assert r.status_code == 503
    assert {k for k, _ in await _kept(db_session, user_id)} == {ka, kb}
    assert (await _row(db_session, user_id)).avatar_s3_key == kb


async def test_list_hides_row_whose_object_is_gone(
    client: AsyncClient, db_session, s3_client, photos_bucket
) -> None:
    h, user_id, (_a, ka), (b, _kb) = await _two(client, db_session, "kept-gone@example.com")
    s3_client.delete_object(Bucket=photos_bucket, Key=ka)
    listed = (await client.get(AVATARS, headers=h)).json()
    assert [x["id"] for x in listed] == [b]
    assert dict(await _kept(db_session, user_id))[ka] is not None


async def test_hidden_row_comes_back_when_object_returns(
    client: AsyncClient, db_session, s3_client, photos_bucket
) -> None:
    h, user_id, (a, ka), _ = await _two(client, db_session, "kept-back@example.com")
    body = s3_client.get_object(Bucket=photos_bucket, Key=ka)["Body"].read()
    s3_client.delete_object(Bucket=photos_bucket, Key=ka)
    assert a not in [x["id"] for x in (await client.get(AVATARS, headers=h)).json()]
    s3_client.put_object(Bucket=photos_bucket, Key=ka, Body=body)
    assert a in [x["id"] for x in (await client.get(AVATARS, headers=h)).json()]
    assert dict(await _kept(db_session, user_id))[ka] is None


async def test_row_missing_seven_days_is_forgotten(
    client: AsyncClient, db_session, s3_client, photos_bucket
) -> None:
    h, user_id, (a, ka), _ = await _two(client, db_session, "kept-forget@example.com")
    s3_client.delete_object(Bucket=photos_bucket, Key=ka)
    await _set_missing(db_session, a, 6)
    await client.get(AVATARS, headers=h)
    assert ka in dict(await _kept(db_session, user_id))
    await _set_missing(db_session, a, 8)
    await client.get(AVATARS, headers=h)
    assert ka not in dict(await _kept(db_session, user_id))


async def test_whole_store_empty_loses_nothing_for_a_week(
    client: AsyncClient, db_session, s3_client, photos_bucket
) -> None:
    h, user_id, (_a, ka), (_b, kb) = await _two(client, db_session, "kept-empty@example.com")
    for k in (ka, kb):
        s3_client.delete_object(Bucket=photos_bucket, Key=k)
    assert (await client.get(AVATARS, headers=h)).json() == []
    assert {k for k, _ in await _kept(db_session, user_id)} == {ka, kb}
    assert (await _row(db_session, user_id)).avatar_s3_key == kb
    assert (await client.get(AVATAR, headers=h)).status_code == 404
    assert (await client.get(ME, headers=h)).json()["avatar"]["kind"] == "photo"


async def test_gone_in_use_picture_hidden_then_forgotten(
    client: AsyncClient, db_session, s3_client, photos_bucket
) -> None:
    h, user_id, _, (b, kb) = await _two(client, db_session, "kept-gone-use@example.com")
    s3_client.delete_object(Bucket=photos_bucket, Key=kb)
    assert b not in [x["id"] for x in (await client.get(AVATARS, headers=h)).json()]
    assert (await client.get(AVATAR, headers=h)).status_code == 404
    assert (await _row(db_session, user_id)).avatar_s3_key == kb
    await _set_missing(db_session, b, 8)
    await client.get(AVATARS, headers=h)
    assert kb not in dict(await _kept(db_session, user_id))
    assert (await client.get(ME, headers=h)).json()["avatar"] == {"kind": "initial"}


async def test_gone_in_use_picture_on_get_avatar_marks_hidden(
    client: AsyncClient, db_session, s3_client, photos_bucket
) -> None:
    h, user_id, _, (_b, kb) = await _two(client, db_session, "kept-gone-get@example.com")
    s3_client.delete_object(Bucket=photos_bucket, Key=kb)
    assert (await client.get(AVATAR, headers=h)).status_code == 404
    assert dict(await _kept(db_session, user_id))[kb] is not None


async def test_list_storage_down_is_503_and_removes_nothing(
    client: AsyncClient, db_session, monkeypatch
) -> None:
    from botocore.exceptions import EndpointConnectionError

    import app.routers.v1.profile as profile_router

    h, user_id, (_a, ka), (_b, kb) = await _two(client, db_session, "kept-down@example.com")

    def down(key: str) -> bool:
        raise EndpointConnectionError(endpoint_url="http://store")

    monkeypatch.setattr(profile_router, "avatar_object_gone", down)
    assert (await client.get(AVATARS, headers=h)).status_code == 503
    assert await _kept(db_session, user_id) == [(ka, None), (kb, None)]


async def test_rollback_pointer_without_row_gets_a_row(client: AsyncClient, db_session) -> None:
    from app.services.avatar import make_avatar_jpeg, store_avatar

    h = await register_and_login(client, "kept-rollback@example.com")
    user_id = (await client.get(ME, headers=h)).json()["id"]
    for _ in range(5):
        assert (await _put(client, h, jpeg_with_exif())).status_code == 200
    key, wrapped = store_avatar(uuid.UUID(user_id), make_avatar_jpeg(jpeg_with_exif()))
    await db_session.execute(
        update(User)
        .where(User.id == user_id)
        .values(avatar_s3_key=key, avatar_dek_ciphertext=wrapped, avatar_icon=None)
    )
    await db_session.commit()
    listed = (await client.get(AVATARS, headers=h)).json()
    assert len(listed) == 6
    assert listed[0]["in_use"] is True
    assert key in dict(await _kept(db_session, user_id))


async def test_icon_after_rollback_keeps_that_picture(client: AsyncClient, db_session) -> None:
    """A picture set by the release before row 94 has no row yet: choosing an icon (or the
    initial) must not leave it behind with nothing pointing at it."""
    from app.services.avatar import make_avatar_jpeg, store_avatar

    h = await register_and_login(client, "kept-rollback-icon@example.com")
    user_id = (await client.get(ME, headers=h)).json()["id"]
    key, wrapped = store_avatar(uuid.UUID(user_id), make_avatar_jpeg(jpeg_with_exif()))
    await db_session.execute(
        update(User)
        .where(User.id == user_id)
        .values(avatar_s3_key=key, avatar_dek_ciphertext=wrapped)
    )
    await db_session.commit()
    assert (await client.patch(ME, json={"avatar_icon": "cat"}, headers=h)).status_code == 200
    assert key in dict(await _kept(db_session, user_id))


# --- Row 94 review: storage calls never hold the account lock -----------------------


def _account_lock_free(sync_engine, user_id: str) -> bool:
    """True if another connection can lock the user row right now (no one holds it)."""
    from sqlalchemy import text
    from sqlalchemy.exc import OperationalError

    with sync_engine.connect() as conn:
        try:
            conn.execute(
                text("SELECT 1 FROM users WHERE id = :id FOR UPDATE NOWAIT"), {"id": user_id}
            )
            return True
        except OperationalError:
            return False
        finally:
            conn.rollback()


async def test_list_checks_files_without_holding_the_account_lock(
    client: AsyncClient, db_session, sync_engine, monkeypatch
) -> None:
    import app.routers.v1.profile as profile_router

    h, user_id, _, _ = await _two(client, db_session, "kept-nolock-list@example.com")
    seen: list[bool] = []

    def probe(key: str) -> bool:
        seen.append(_account_lock_free(sync_engine, user_id))
        return False

    monkeypatch.setattr(profile_router, "avatar_object_gone", probe)
    assert (await client.get(AVATARS, headers=h)).status_code == 200
    assert seen == [True, True]


async def test_delete_removes_file_without_holding_the_account_lock(
    client: AsyncClient, db_session, sync_engine, monkeypatch
) -> None:
    import app.routers.v1.profile as profile_router

    h, user_id, (a, ka), _ = await _two(client, db_session, "kept-nolock-del@example.com")
    seen: list[bool] = []
    real = profile_router.delete_object

    def probe(key: str) -> None:
        seen.append(_account_lock_free(sync_engine, user_id))
        real(key)

    monkeypatch.setattr(profile_router, "delete_object", probe)
    assert (await client.delete(f"{AVATARS}/{a}", headers=h)).status_code == 200
    assert seen == [True]
    assert ka not in dict(await _kept(db_session, user_id))


async def test_use_needs_no_storage(client: AsyncClient, db_session, monkeypatch) -> None:
    from botocore.exceptions import EndpointConnectionError

    import app.routers.v1.profile as profile_router

    h, user_id, (a, ka), _ = await _two(client, db_session, "kept-use-nostore@example.com")

    def down(key: str) -> bool:
        raise EndpointConnectionError(endpoint_url="http://store")

    monkeypatch.setattr(profile_router, "avatar_object_gone", down)
    assert (await client.put(f"{AVATARS}/{a}/use", headers=h)).status_code == 200
    assert (await _row(db_session, user_id)).avatar_s3_key == ka


def test_file_checks_use_short_timeouts() -> None:
    from app.core.dependencies import get_s3_quick

    cfg = get_s3_quick().meta.config
    assert cfg.connect_timeout <= 2
    assert cfg.read_timeout <= 5
    assert cfg.retries["total_max_attempts"] == 1
