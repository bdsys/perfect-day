"""A photo attached to another diary at the very moment its own diary is erased."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.database import get_session_factory
from app.models import Diary, EntryPhoto, Photo, User
from app.workers.hard_delete import hard_delete_diary
from tests.fixtures.factories import make_diary, make_entry, make_entry_photo, make_user
from tests.integration.photo_helpers import jpeg_with_exif, register_and_login, upload_photo
from tests.integration.test_erase_deleted import (
    _keys,
    _stored_photo,
    _until_someone_waits_for_a_lock,
)


async def _overdue_diary(db, owner) -> Diary:
    diary = await make_diary(db, owner=owner, name="Doomed")
    diary.deleted_at = datetime.now(tz=UTC) - timedelta(days=31)
    diary.hard_delete_after = datetime.now(tz=UTC) - timedelta(days=1)
    await db.commit()
    return diary


async def test_attached_just_before_the_photo_survives(
    client, db_engine, db_session, s3_client, photos_bucket
):
    owner = await make_user(db_session)
    doomed = await _overdue_diary(db_session, owner)
    live_entry = await make_entry(db_session, await make_diary(db_session, owner=owner))
    photo = await _stored_photo(db_session, s3_client, photos_bucket, owner, None)
    alone = await _stored_photo(db_session, s3_client, photos_bucket, owner, None)
    entry = await make_entry(db_session, doomed)
    for p in (photo, alone):
        await make_entry_photo(db_session, entry=entry, photo=p)
    await db_session.commit()

    async with async_sessionmaker(db_engine)() as attaching:
        attaching.add(EntryPhoto(entry_id=live_entry.id, photo_id=photo.id))
        await attaching.flush()
        job = asyncio.create_task(hard_delete_diary(doomed.id))
        await _until_someone_waits_for_a_lock()
        await attaching.commit()
    await asyncio.wait_for(job, 20)

    # The photo is in the live diary with all its files; the one nobody took is gone.
    left = await db_session.scalars(select(Photo.id))
    assert list(left) == [photo.id]
    assert _keys(s3_client, photos_bucket, f"{owner.id}/") == {
        photo.s3_key,
        photo.thumbnail_s3_key,
        photo.display_s3_key,
    }
    links = await db_session.scalars(select(EntryPhoto.entry_id))
    assert list(links) == [live_entry.id]
    assert await db_session.scalar(select(func.count()).select_from(Diary)) == 1


async def test_attached_just_after_says_not_found(client, db_session):
    """The erasing holds the photo: attaching waits, and doesn't fail on a missing row."""
    auth = await register_and_login(client, "attach-late@example.com")
    await db_session.execute(update(User).values(subscription_tier="plus"))
    await db_session.commit()
    photo_id = await upload_photo(client, auth, jpeg_with_exif())
    diary = await client.post("/v1/diaries", json={"name": "D", "timezone": "UTC"}, headers=auth)
    entry = await client.post(
        f"/v1/diaries/{diary.json()['id']}/entries", json={"entry_date": "2026-01-01"}, headers=auth
    )
    url = f"/v1/entries/{entry.json()['id']}/photos"

    async with get_session_factory()() as erasing_it:
        await erasing_it.execute(
            select(Photo.id).where(Photo.id == uuid.UUID(photo_id)).with_for_update()
        )
        attach = asyncio.create_task(client.post(url, json={"photo_id": photo_id}, headers=auth))
        await _until_someone_waits_for_a_lock()
        await erasing_it.execute(text("DELETE FROM photos WHERE id = :id"), {"id": photo_id})
        await erasing_it.commit()

    r = await asyncio.wait_for(attach, 20)
    assert r.status_code == 404 and "photo_not_found" in r.text, r.text
