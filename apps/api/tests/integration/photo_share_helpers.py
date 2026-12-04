"""Shared setup for the send-photos (row 72) integration tests."""

from __future__ import annotations

import uuid

from sqlalchemy import select

from app.models import Diary, Entry, Photo, User
from tests.fixtures.factories import make_entry, make_entry_photo, make_photo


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
