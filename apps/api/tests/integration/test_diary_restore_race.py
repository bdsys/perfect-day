"""A diary restored at its 30-day deadline is never erased by the hourly delete job.

The job lists the due diaries first and deletes them one by one later, and it deletes
photos from storage, which no rollback brings back. So the delete and the restore take
the same row lock, and each checks again under it.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text

from app.models import Diary, Entry, Photo
from tests.fixtures.factories import (
    make_diary,
    make_entry,
    make_entry_photo,
    make_photo,
    make_user,
    mark_due_for_hard_delete,
)
from tests.integration.race_helpers import blocked_or_done

PASSWORD = "Password1!"  # noqa: S105


def _object_exists(s3_client, bucket: str, key: str) -> bool:
    listed = s3_client.list_objects_v2(Bucket=bucket, Prefix=key).get("Contents", [])
    return [o["Key"] for o in listed] == [key]


async def _diary_with_photo(db_session, s3_client, bucket, *, due: bool):
    """(user, diary id, photo): one entry with one stored photo."""
    user = await make_user(db_session)
    diary = await make_diary(db_session, user)
    entry = await make_entry(db_session, diary)
    photo = await make_photo(db_session, user=user)
    await make_entry_photo(db_session, entry=entry, photo=photo)
    if due:
        now = datetime.now(tz=UTC)
        diary.deleted_at = now - timedelta(days=30)
        diary.hard_delete_after = now - timedelta(seconds=1)
    await db_session.commit()
    s3_client.put_object(Bucket=bucket, Key=photo.s3_key, Body=b"photo")
    return user, diary.id, photo


async def _count(db_session, model, row_id: uuid.UUID) -> int:
    db_session.expire_all()
    rows = await db_session.execute(select(model.id).where(model.id == row_id))
    return len(rows.all())


async def _auth(client, email: str) -> dict[str, str]:
    r = await client.post("/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def test_restore_saved_while_the_job_runs_keeps_the_diary(
    client, db_session, db_engine, s3_client, photos_bucket
):
    """A restore accepted just before the deadline is still saving when the job picks the
    diary. The job waits for it, sees the diary is no longer due, and touches nothing."""
    from app.workers.beat_tasks import _process_hard_deletes

    _, diary_id, photo = await _diary_with_photo(db_session, s3_client, photos_bucket, due=True)
    photo_id, key = photo.id, photo.s3_key

    async with db_engine.connect() as restore:
        await restore.execute(
            text("UPDATE diaries SET deleted_at = NULL, hard_delete_after = NULL WHERE id = :id"),
            {"id": diary_id},
        )
        job = asyncio.create_task(_process_hard_deletes())
        await blocked_or_done(db_engine, job)
        await restore.commit()
        await job

    assert _object_exists(s3_client, photos_bucket, key)
    assert await _count(db_session, Diary, diary_id) == 1
    assert await _count(db_session, Photo, photo_id) == 1


async def test_diary_restored_after_the_job_picked_it_is_kept(
    client, db_session, s3_client, photos_bucket
):
    """The restore is already saved when the job gets to this diary."""
    from app.workers.hard_delete import hard_delete_diary

    _, diary_id, photo = await _diary_with_photo(db_session, s3_client, photos_bucket, due=False)
    key = photo.s3_key

    await hard_delete_diary(diary_id)

    assert _object_exists(s3_client, photos_bucket, key)
    assert await _count(db_session, Diary, diary_id) == 1


async def test_restore_that_waited_past_the_deadline_is_refused(client, db_session, db_engine):
    """The restore read a deadline still to come, then waited for the row until it had
    passed. It must say so, not report a restore the job may be undoing."""
    user = await make_user(db_session)
    diary = await make_diary(db_session, user)
    diary.deleted_at = datetime.now(tz=UTC) - timedelta(days=29)
    diary.hard_delete_after = datetime.now(tz=UTC) + timedelta(days=1)
    await db_session.commit()
    diary_id = diary.id
    auth = await _auth(client, user.email)

    async with db_engine.connect() as other:
        await other.execute(
            text(
                "UPDATE diaries SET hard_delete_after = now() - interval '1 second' WHERE id = :id"
            ),
            {"id": diary_id},
        )
        restore = asyncio.create_task(client.post(f"/v1/diaries/{diary_id}/restore", headers=auth))
        await blocked_or_done(db_engine, restore)
        await other.commit()
        r = await restore

    assert r.status_code == 410, r.text
    db_session.expire_all()
    stored = (await db_session.execute(select(Diary).where(Diary.id == diary_id))).scalar_one()
    assert stored.deleted_at is not None


async def test_restore_during_the_delete_finds_no_diary(client, db_session, db_engine):
    """The job is deleting the diary; a restore waits for it and then answers 404."""
    user = await make_user(db_session)
    diary = await make_diary(db_session, user)
    diary.deleted_at = datetime.now(tz=UTC) - timedelta(days=29)
    diary.hard_delete_after = datetime.now(tz=UTC) + timedelta(days=1)
    await db_session.commit()
    diary_id = diary.id
    auth = await _auth(client, user.email)

    async with db_engine.connect() as job:
        await job.execute(text("DELETE FROM diaries WHERE id = :id"), {"id": diary_id})
        restore = asyncio.create_task(client.post(f"/v1/diaries/{diary_id}/restore", headers=auth))
        await blocked_or_done(db_engine, restore)
        await job.commit()
        (r,) = await asyncio.gather(restore, return_exceptions=True)

    assert not isinstance(r, BaseException), repr(r)
    assert r.status_code == 404, r.text


async def test_deleting_an_account_still_erases_its_live_diaries(
    client, db_session, s3_client, photos_bucket
):
    """The account is due; its diary never was. Both go, photo included."""
    from app.workers.hard_delete import hard_delete_user

    user, diary_id, photo = await _diary_with_photo(db_session, s3_client, photos_bucket, due=False)
    key, user_id = photo.s3_key, user.id
    await mark_due_for_hard_delete(db_session, user)

    await hard_delete_user(user_id)

    assert not _object_exists(s3_client, photos_bucket, key)
    assert await _count(db_session, Diary, diary_id) == 0
    db_session.expire_all()
    assert (await db_session.execute(select(Entry.id))).all() == []
