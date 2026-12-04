"""Making the recipient's own copy of sent photos (tracker row 72)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, update

from app.models import Diary, EntryPhoto, Photo, ReceivedPhoto, User
from tests.fixtures.factories import make_entry
from tests.integration.party_helpers import _owner
from tests.integration.photo_helpers import gps_of, jpeg_with_exif, upload_photo
from tests.integration.sharing_helpers import register


@pytest.fixture(autouse=True)
def queued(monkeypatch):
    ids: list[uuid.UUID] = []
    monkeypatch.setattr(
        "app.services.photo_shares.queue_shared_photo", lambda rid: ids.append(uuid.UUID(str(rid)))
    )
    monkeypatch.setattr(
        "app.workers.shared_photos.queue_copy", lambda rid: ids.append(uuid.UUID(str(rid)))
    )
    return ids


async def _received(client, db, email, body: bytes | None = None, content_type="image/jpeg"):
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


async def _copy(rid) -> None:
    from app.workers.shared_photos import copy_shared_photo_now

    await copy_shared_photo_now(rid)


async def _fresh(db, model, key):
    db.expire_all()
    return await db.get(model, key)


async def test_copy_belongs_to_the_recipient_and_has_no_location(client, db_session):
    row, headers, source_id = await _received(client, db_session, "copy-gps@example.com")
    await _copy(row.id)
    row = await _fresh(db_session, ReceivedPhoto, row.id)
    assert row.status == "ready"
    copy = await db_session.get(Photo, row.photo_id)
    recipient = (
        await db_session.execute(select(User).where(User.email == "copy-gps@example.com"))
    ).scalar_one()
    assert copy.id != source_id
    assert (copy.user_id, copy.source) == (recipient.id, "shared")
    assert (copy.lat, copy.lon) == (None, None)
    # The recipient owns it, so this is the stored original, not a re-saved one.
    full = await client.get(f"/v1/photos/{copy.id}?kind=full", headers=headers)
    assert full.status_code == 200
    assert gps_of(full.content) == {}


async def test_taken_at_is_kept(client, db_session):
    body = jpeg_with_exif(taken="2026:03:14 10:30:00")
    row, _, _ = await _received(client, db_session, "copy-time@example.com", body)
    await _copy(row.id)
    row = await _fresh(db_session, ReceivedPhoto, row.id)
    copy = await db_session.get(Photo, row.photo_id)
    assert copy.taken_at.replace(tzinfo=None) == datetime(2026, 3, 14, 10, 30)


async def test_a_missing_source_marks_failed(client, db_session):
    row, _, source_id = await _received(client, db_session, "copy-gone@example.com")
    await db_session.execute(delete(Photo).where(Photo.id == source_id))
    await db_session.commit()
    await _copy(row.id)
    row = await _fresh(db_session, ReceivedPhoto, row.id)
    assert (row.status, row.photo_id) == ("failed", None)


async def test_an_unreadable_original_falls_back_to_the_display_copy(
    client, db_session, monkeypatch
):
    from tests.integration.photo_helpers import heic_bytes

    row, _, source_id = await _received(
        client, db_session, "copy-fallback@example.com", heic_bytes(), "image/heic"
    )
    source = await db_session.get(Photo, source_id)
    assert source.display_s3_key is not None
    import app.workers.shared_photos as worker
    from app.services.photo_ingest import UnsupportedPhoto

    real = worker.reencode_guest_photo
    calls: list[int] = []

    def first_fails(data):
        calls.append(len(data))
        if len(calls) == 1:
            raise UnsupportedPhoto("image/heic")
        return real(data)

    monkeypatch.setattr(worker, "reencode_guest_photo", first_fails)
    await _copy(row.id)
    row = await _fresh(db_session, ReceivedPhoto, row.id)
    assert row.status == "ready"
    assert len(calls) == 2


async def test_a_running_copy_waits_for_the_lock(client, db_session):
    from app.core.dependencies import get_redis
    from app.workers.guest_photos import REENCODE_LOCK_KEY
    from app.workers.shared_photos import ReencodeBusy

    row, _, _ = await _received(client, db_session, "copy-busy@example.com")
    redis = get_redis()
    await redis.set(REENCODE_LOCK_KEY, "someone", px=60_000)
    try:
        with pytest.raises(ReencodeBusy):
            await _copy(row.id)
    finally:
        await redis.delete(REENCODE_LOCK_KEY)
    row = await _fresh(db_session, ReceivedPhoto, row.id)
    assert row.status == "processing"


async def test_the_sweep_requeues_stuck_rows_then_gives_up(client, db_session, queued):
    from app.services.photo_shares import sweep_received_photos

    row, _, _ = await _received(client, db_session, "copy-stuck@example.com")
    queued.clear()
    old = datetime.now(tz=UTC) - timedelta(minutes=20)
    await db_session.execute(
        update(ReceivedPhoto).where(ReceivedPhoto.id == row.id).values(received_at=old)
    )
    await db_session.commit()
    done = await sweep_received_photos(db_session)
    assert done == {"requeued": 1, "failed": 0}
    assert queued == [row.id]
    await db_session.execute(
        update(ReceivedPhoto).where(ReceivedPhoto.id == row.id).values(attempts=3)
    )
    await db_session.commit()
    done = await sweep_received_photos(db_session)
    assert done == {"requeued": 0, "failed": 1}
    row = await _fresh(db_session, ReceivedPhoto, row.id)
    assert row.status == "failed"


async def test_deleting_the_senders_photo_later_keeps_the_copy(client, db_session):
    row, headers, source_id = await _received(client, db_session, "copy-keep@example.com")
    await _copy(row.id)
    row = await _fresh(db_session, ReceivedPhoto, row.id)
    await db_session.execute(delete(Photo).where(Photo.id == source_id))
    await db_session.commit()
    row = await _fresh(db_session, ReceivedPhoto, row.id)
    assert row.status == "ready" and row.photo_id is not None
    thumb = await client.get(f"/v1/photos/{row.photo_id}?kind=thumb", headers=headers)
    assert thumb.status_code == 200


async def test_copying_twice_makes_one_photo(client, db_session):
    row, _, _ = await _received(client, db_session, "copy-twice@example.com")
    await _copy(row.id)
    await _copy(row.id)
    recipient = (
        await db_session.execute(select(User).where(User.email == "copy-twice@example.com"))
    ).scalar_one()
    count = (
        (await db_session.execute(select(Photo.id).where(Photo.user_id == recipient.id)))
        .scalars()
        .all()
    )
    assert len(count) == 1
