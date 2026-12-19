"""Row 121: GET /v1/photos/{id}?kind=screen, under the same access rule as the other kinds."""

from __future__ import annotations

import io
import uuid

from PIL import Image
from sqlalchemy import select

from app.core.security import create_access_token
from app.models import DiaryPermission, User
from tests.fixtures.factories import make_diary, make_entry, make_user
from tests.integration.photo_helpers import (
    gps_heic_bytes,
    gps_of,
    jpeg_with_exif,
    register_and_login,
    upload_photo,
)


async def _shared_photo(client, db_session, email: str, body: bytes, mime: str = "image/jpeg"):
    """A photo on a published entry of *email*'s diary, and a viewer of that diary."""
    owner_auth = await register_and_login(client, email)
    owner = (await db_session.execute(select(User).where(User.email == email))).scalar_one()
    viewer = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    entry = await make_entry(db_session, diary, status="published")
    db_session.add(DiaryPermission(diary_id=diary.id, user_id=viewer.id, role="viewer"))
    await db_session.commit()
    pid = await upload_photo(client, owner_auth, body, mime)
    r = await client.post(
        f"/v1/entries/{entry.id}/photos", json={"photo_id": pid}, headers=owner_auth
    )
    assert r.status_code in (200, 201), r.text
    auth = {"Authorization": f"Bearer {create_access_token(viewer.id)}"}
    return pid, entry, auth


async def test_viewer_gets_a_screen_copy_without_location(client, db_session):
    body = jpeg_with_exif()
    assert gps_of(body)
    pid, entry, auth = await _shared_photo(client, db_session, "screen1@example.com", body)
    r = await client.get(f"/v1/photos/{pid}?kind=screen", headers=auth)
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    assert not gps_of(r.content)
    assert max(Image.open(io.BytesIO(r.content)).size) <= 1280

    entry.status = "draft"
    await db_session.commit()
    assert (await client.get(f"/v1/photos/{pid}?kind=screen", headers=auth)).status_code == 404


async def test_heic_works(client, db_session):
    pid, _, auth = await _shared_photo(
        client, db_session, "screen2@example.com", gps_heic_bytes(), "image/heic"
    )
    r = await client.get(f"/v1/photos/{pid}?kind=screen", headers=auth)
    assert r.status_code == 200
    assert Image.open(io.BytesIO(r.content)).format == "JPEG"
    assert not gps_of(r.content)


async def test_unknown_photo_is_404(client):
    h = await register_and_login(client, "screen3@example.com")
    r = await client.get(f"/v1/photos/{uuid.uuid4()}?kind=screen", headers=h)
    assert r.status_code == 404


async def test_unreadable_photo_is_409(client, db_session, monkeypatch):
    from app.routers.v1 import photos as router

    pid, _, auth = await _shared_photo(
        client, db_session, "screen4@example.com", jpeg_with_exif()
    )

    def broken(data: bytes) -> bytes:
        raise ValueError("unreadable_image")

    monkeypatch.setattr(router, "make_screen_jpeg", broken)
    r = await client.get(f"/v1/photos/{pid}?kind=screen", headers=auth)
    assert r.status_code == 409
    assert r.json()["error"]["message"] == "unreadable_photo"
