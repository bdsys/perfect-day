"""Shared setup for the send-photos (row 72) integration tests."""

from __future__ import annotations

import uuid

from sqlalchemy import select

from app.models import Diary, Entry, EntryPhoto, Photo, ReceivedPhoto, User
from tests.fixtures.factories import make_entry, make_entry_photo, make_photo
from tests.integration.party_helpers import _owner
from tests.integration.photo_helpers import jpeg_with_exif, upload_photo
from tests.integration.sharing_helpers import register


async def entry_with_photos(db, did: str, n: int = 2) -> tuple[Entry, list[Photo]]:
    """An entry in the diary with *n* of the owner's photos on it."""
    diary = (await db.execute(select(Diary).where(Diary.id == uuid.UUID(did)))).scalar_one()
    owner = await db.get(User, diary.owner_user_id)
    entry = await make_entry(db, diary)
    photos = []
    for i in range(n):
        photo = await make_photo(db, user=owner)
        await make_entry_photo(db, entry=entry, photo=photo, position=i)
        photos.append(photo)
    await db.commit()
    return entry, photos


async def send(client, headers, entry, photos, expect=201) -> dict:
    r = await client.post(
        f"/v1/entries/{entry.id}/photo-shares",
        json={"photo_ids": [str(p.id) for p in photos]},
        headers=headers,
    )
    assert r.status_code == expect, r.text
    return r.json()


async def received_photo(client, db, email, body: bytes | None = None, content_type="image/jpeg"):
    """Owner uploads a photo onto an entry and sends it; *email* claims. Returns the row."""
    owner, did = await _owner(client, f"owner-{email}", name="Sam")
    pid = await upload_photo(client, owner, body or jpeg_with_exif(), content_type)
    diary = (await db.execute(select(Diary).where(Diary.id == uuid.UUID(did)))).scalar_one()
    entry = await make_entry(db, diary)
    db.add(EntryPhoto(entry_id=entry.id, photo_id=uuid.UUID(pid), position=0))
    await db.commit()
    r = await client.post(
        f"/v1/entries/{entry.id}/photo-shares", json={"photo_ids": [pid]}, headers=owner
    )
    assert r.status_code == 201, r.text
    headers = await register(client, email)
    claim = await client.post(
        "/v1/photo-shares/claim", json={"token": r.json()["url_token"]}, headers=headers
    )
    assert claim.status_code == 200, claim.text
    user = (await db.execute(select(User).where(User.email == email))).scalar_one()
    row = (
        await db.execute(select(ReceivedPhoto).where(ReceivedPhoto.user_id == user.id))
    ).scalar_one()
    return row, headers, uuid.UUID(pid)


async def copy_now(rid) -> None:
    from app.workers.shared_photos import copy_shared_photo_now

    await copy_shared_photo_now(rid)
