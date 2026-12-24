"""The nightly job that erases photos and trashed entries deleted 30 days ago."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
import structlog
from botocore.exceptions import ClientError
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker
from structlog.testing import capture_logs

import app.workers.erase as erase
import app.workers.tasks as tasks
from app.core.database import get_db, get_session_factory
from app.models import (
    AdminStatus,
    AiDraftJob,
    AiDraftSpend,
    BackfillRun,
    Diary,
    Entry,
    EntryComment,
    EntryPhoto,
    EntryReaction,
    ErasedHappening,
    Event,
    LLMGeneration,
    Photo,
    PhotoShare,
    PhotoShareItem,
    ReceivedPhoto,
    RuleSeriesClaim,
    User,
)
from app.services import erasing
from app.workers.backfill import run_backfill
from app.workers.erase import erase_deleted
from tests.fixtures.factories import (
    make_diary,
    make_entry,
    make_entry_photo,
    make_event,
    make_photo,
    make_user,
)
from tests.integration.photo_helpers import jpeg_with_exif, register_and_login, upload_photo
from tests.integration.test_name_rule_limit import ANYTHING, _add_rule

NOW = datetime.now(tz=UTC)
START = (NOW - timedelta(days=40)).replace(minute=0, second=0, microsecond=0)


def ago(days: float) -> datetime:
    return NOW - timedelta(days=days)


@pytest.fixture(autouse=True)
def drafts(client):
    """The app's own engine and storage (client); drafts are recorded, not queued."""
    with patch("app.workers.tasks.generate_entry_draft") as task:
        yield task


async def _since(db, when: datetime) -> None:
    await db.execute(delete(AdminStatus))  # the first test in a fresh database has 0063's row
    db.add(AdminStatus(key=erasing.SINCE_KEY, value={"since": when.isoformat()}))
    await db.commit()


@pytest.fixture
async def long_running(db_session):
    """The feature arrived long ago: only each item's own 30 days count."""
    await _since(db_session, ago(400))


@pytest.fixture
async def diary(db_session) -> Diary:
    owner = await make_user(db_session, subscription_tier="plus")
    return await make_diary(db_session, owner=owner, timezone="UTC")


async def _owner(db, diary):
    return await db.get(User, diary.owner_user_id)


async def _trashed(db, diary, days: float = 31, **kwargs) -> Entry:
    entry = await make_entry(db, diary, **kwargs)
    entry.deleted_at = ago(days)
    await db.commit()
    return entry


async def _there(db, model, item_id) -> bool:
    return (
        await db.execute(select(func.count()).select_from(model).where(model.id == item_id))
    ).scalar_one() == 1


def _keys(s3_client, bucket, prefix) -> set[str]:
    listed = s3_client.list_objects_v2(Bucket=bucket, Prefix=prefix)
    return {o["Key"] for o in listed.get("Contents", [])}


async def _stored_photo(db, s3_client, bucket, user, days: float | None = 31) -> Photo:
    """A photo with a file for each of its sizes, deleted *days* ago."""
    photo = await make_photo(db, user=user)
    base = f"{user.id}/{photo.id}"
    photo.s3_key = f"{base}.enc"
    photo.thumbnail_s3_key = f"{base}_thumb.enc"
    photo.display_s3_key = f"{base}_display.enc"
    photo.deleted_at = ago(days) if days is not None else None
    for key in (photo.s3_key, photo.thumbnail_s3_key, photo.display_s3_key):
        s3_client.put_object(Bucket=bucket, Key=key, Body=b"x")
    await db.commit()
    return photo


def _storage_error() -> ClientError:
    return ClientError({"Error": {"Code": "ServiceUnavailable", "Message": "secret-key"}}, "Delete")


# ---------------------------------------------------------------------------
# When
# ---------------------------------------------------------------------------


class TestWhen:
    async def test_thirty_days_from_the_deletion(
        self, db_session, diary, long_running, s3_client, photos_bucket
    ):
        owner = await _owner(db_session, diary)
        old, recent = (
            await _trashed(db_session, diary, 30.01),
            await _trashed(db_session, diary, 29),
        )
        live = await make_entry(db_session, diary)
        old_photo = await _stored_photo(db_session, s3_client, photos_bucket, owner, 30.01)
        new_photo = await _stored_photo(db_session, s3_client, photos_bucket, owner, 29)
        kept = await _stored_photo(db_session, s3_client, photos_bucket, owner, None)

        report = await erase_deleted(now=NOW)

        assert (report.entries.erased, report.entries.waiting) == (1, 1)
        assert (report.photos.erased, report.photos.waiting) == (1, 1)
        assert not await _there(db_session, Entry, old.id)
        assert await _there(db_session, Entry, recent.id)
        assert await _there(db_session, Entry, live.id)
        assert not await _there(db_session, Photo, old_photo.id)
        assert _keys(s3_client, photos_bucket, f"{owner.id}/") == {
            *(new_photo.s3_key, new_photo.thumbnail_s3_key, new_photo.display_s3_key),
            *(kept.s3_key, kept.thumbnail_s3_key, kept.display_s3_key),
        }

    async def test_an_entry_just_for_us_goes_like_any_other(
        self, db_session, diary, long_running, s3_client, photos_bucket
    ):
        owner = await _owner(db_session, diary)
        old = await _trashed(db_session, diary, 30.01, status="just_us")
        live = await make_entry(db_session, diary, status="just_us")
        photo = await _stored_photo(db_session, s3_client, photos_bucket, owner, 30.01)
        await make_entry_photo(db_session, entry=old, photo=photo)
        await db_session.commit()

        report = await erase_deleted(now=NOW)

        assert (report.entries.erased, report.photos.erased) == (1, 1)
        assert not await _there(db_session, Entry, old.id)
        assert await _there(db_session, Entry, live.id)
        assert _keys(s3_client, photos_bucket, f"{owner.id}/") == set()

    async def test_nothing_goes_one_second_early(
        self, db_session, diary, long_running, s3_client, photos_bucket
    ):
        owner = await _owner(db_session, diary)
        ages = (0, 1, 15, 30 - 1 / 86400)
        entries = [await _trashed(db_session, diary, d) for d in ages]
        photos = [await _stored_photo(db_session, s3_client, photos_bucket, owner, d) for d in ages]

        report = await erase_deleted(now=NOW)

        assert (report.entries.erased, report.entries.waiting) == (0, 4)
        assert (report.photos.erased, report.photos.waiting) == (0, 4)
        assert all([await _there(db_session, Entry, e.id) for e in entries])
        assert all([await _there(db_session, Photo, p.id) for p in photos])
        assert len(_keys(s3_client, photos_bucket, f"{owner.id}/")) == 12

        report = await erase_deleted(now=NOW + timedelta(seconds=2))
        assert (report.entries.erased, report.photos.erased) == (1, 1)

    async def test_older_trash_gets_thirty_days_from_the_release(self, db_session, diary):
        await _since(db_session, ago(29))
        entry = await _trashed(db_session, diary, 300)

        report = await erase_deleted(now=NOW)
        assert (report.entries.due, report.entries.waiting) == (0, 1)
        assert await _there(db_session, Entry, entry.id)

        await erase_deleted(now=NOW + timedelta(days=1, minutes=1))
        assert not await _there(db_session, Entry, entry.id)

    async def test_a_missing_release_date_starts_the_clock_now(self, db_session, diary):
        await db_session.execute(delete(AdminStatus))
        entry = await _trashed(db_session, diary, 300)

        await erase_deleted(now=NOW)

        assert await _there(db_session, Entry, entry.id)
        assert await erasing.erasing_since(db_session) == NOW

    async def test_the_trash_says_when_each_entry_goes(self, client, db_session):
        auth = await register_and_login(client, "erases-at@example.com")
        diary_id = (
            await client.post("/v1/diaries", json={"name": "D", "timezone": "UTC"}, headers=auth)
        ).json()["id"]
        ids = []
        for _ in range(2):
            body = {"entry_date": "2026-01-01"}
            r = await client.post(f"/v1/diaries/{diary_id}/entries", json=body, headers=auth)
            ids.append(r.json()["id"])
            assert r.json()["erases_at"] is None
            await client.delete(f"/v1/entries/{ids[-1]}", headers=auth)
        since = ago(5)
        await _since(db_session, since)
        await db_session.execute(
            update(Entry).where(Entry.id == uuid.UUID(ids[0])).values(deleted_at=ago(90))
        )
        await db_session.commit()

        rows = (await client.get(f"/v1/diaries/{diary_id}/entries/trash", headers=auth)).json()

        got = {r["id"]: r for r in rows}
        assert datetime.fromisoformat(got[ids[0]]["erases_at"]) == since + timedelta(days=30)
        newer = got[ids[1]]
        assert datetime.fromisoformat(newer["erases_at"]) == datetime.fromisoformat(
            newer["deleted_at"]
        ) + timedelta(days=30)

    async def test_dry_run_counts_and_changes_nothing(
        self, db_session, diary, s3_client, photos_bucket
    ):
        owner = await _owner(db_session, diary)
        entry = await _trashed(db_session, diary, 3)
        photo = await _stored_photo(db_session, s3_client, photos_bucket, owner, 40)

        report = await erase_deleted(now=NOW, dry_run=True)
        ahead = await erase_deleted(now=NOW + timedelta(days=31), dry_run=True)

        assert (report.entries.due, report.photos.due, report.photos.waiting) == (0, 0, 1)
        assert await erasing.erasing_since(db_session) is None  # not even the clock
        assert ahead.entries.erased == ahead.photos.erased == 0
        assert await _there(db_session, Entry, entry.id)
        assert await _there(db_session, Photo, photo.id)
        assert len(_keys(s3_client, photos_bucket, f"{owner.id}/")) == 3

    async def test_dry_run_can_look_ahead(self, db_session, diary, long_running):
        await _trashed(db_session, diary, 3)
        report = await erase_deleted(now=NOW + timedelta(days=28), dry_run=True)
        assert (report.entries.due, report.entries.waiting) == (1, 0)

    async def test_a_run_has_a_limit_and_the_next_goes_on(self, db_session, diary, long_running):
        for _ in range(3):
            await _trashed(db_session, diary)
        first = await erase_deleted(now=NOW, limit=2)
        assert (first.entries.due, first.entries.erased) == (3, 2)
        assert (await erase_deleted(now=NOW, limit=2)).entries.erased == 1


# ---------------------------------------------------------------------------
# Photos
# ---------------------------------------------------------------------------


class TestPhotos:
    async def test_an_uploaded_photo_leaves_no_file_behind(
        self, client, db_session, long_running, s3_client, photos_bucket
    ):
        auth = await register_and_login(client, "erase-upload@example.com")
        photo_id = uuid.UUID(await upload_photo(client, auth, jpeg_with_exif()))
        owner_id = await db_session.scalar(select(Photo.user_id).where(Photo.id == photo_id))
        assert _keys(s3_client, photos_bucket, f"{owner_id}/")
        assert (await client.delete(f"/v1/photos/{photo_id}", headers=auth)).status_code == 204

        await erase_deleted(now=NOW + timedelta(days=29))
        assert await _there(db_session, Photo, photo_id)
        await erase_deleted(now=datetime.now(tz=UTC) + timedelta(days=30))

        assert not await _there(db_session, Photo, photo_id)
        assert _keys(s3_client, photos_bucket, f"{owner_id}/") == set()

    async def test_a_size_its_row_never_heard_of_goes_too(
        self, db_session, diary, long_running, s3_client, photos_bucket
    ):
        owner = await _owner(db_session, diary)
        photo = await _stored_photo(db_session, s3_client, photos_bucket, owner)
        photo.display_s3_key = photo.thumbnail_s3_key = None
        await db_session.commit()
        await erase_deleted(now=NOW)
        assert _keys(s3_client, photos_bucket, f"{owner.id}/") == set()

    async def test_a_deleted_photo_is_on_no_entry_and_its_entries_stay(
        self, client, db_session, long_running
    ):
        """The link in entry_photos is no "use": the entry stopped showing it at once."""
        auth = await register_and_login(client, "erase-linked@example.com")
        await db_session.execute(update(User).values(subscription_tier="plus"))
        await db_session.commit()
        diary_id = (
            await client.post("/v1/diaries", json={"name": "D", "timezone": "UTC"}, headers=auth)
        ).json()["id"]
        r = await client.post(
            f"/v1/diaries/{diary_id}/entries", json={"entry_date": "2026-01-01"}, headers=auth
        )
        entry_id = r.json()["id"]
        gone = await upload_photo(client, auth, jpeg_with_exif())
        stays = await upload_photo(client, auth, jpeg_with_exif(taken="2025:08:15 10:00:00"))
        for photo_id in (gone, stays):
            await client.post(
                f"/v1/entries/{entry_id}/photos", json={"photo_id": photo_id}, headers=auth
            )
        await client.delete(f"/v1/photos/{gone}", headers=auth)
        before = (await client.get(f"/v1/entries/{entry_id}", headers=auth)).json()
        assert [p["id"] for p in before["photos"]] == [stays]

        await erase_deleted(now=datetime.now(tz=UTC) + timedelta(days=30))

        assert not await _there(db_session, Photo, uuid.UUID(gone))
        after = (await client.get(f"/v1/entries/{entry_id}", headers=auth)).json()
        assert [p["id"] for p in after["photos"]] == [stays]
        assert (await client.get(f"/v1/photos/{stays}", headers=auth)).status_code == 200

    async def test_sent_photos_belong_to_who_got_them(
        self, db_session, diary, long_running, s3_client, photos_bucket
    ):
        owner, friend = await _owner(db_session, diary), await make_user(db_session)
        source = await _stored_photo(db_session, s3_client, photos_bucket, owner)
        copy = await _stored_photo(db_session, s3_client, photos_bucket, friend, None)
        share = PhotoShare(diary_id=diary.id, expires_at=ago(20), created_by_user_id=owner.id)
        db_session.add(share)
        await db_session.flush()
        db_session.add(PhotoShareItem(share_id=share.id, position=0, photo_id=source.id))
        box = ReceivedPhoto(
            user_id=friend.id,
            share_id=share.id,
            source_photo_id=source.id,
            photo_id=copy.id,
            from_name="A",
            status="ready",
        )
        db_session.add(box)
        await db_session.commit()

        await erase_deleted(now=NOW)

        assert not await _there(db_session, Photo, source.id)
        assert await _there(db_session, Photo, copy.id)
        assert await _there(db_session, ReceivedPhoto, box.id)
        assert len(_keys(s3_client, photos_bucket, f"{friend.id}/")) == 3

    @pytest.mark.parametrize("use", ["box", "copying", "cover"])
    async def test_a_photo_something_live_needs_is_held(
        self, db_session, diary, long_running, s3_client, photos_bucket, use
    ):
        owner = await _owner(db_session, diary)
        photo = await _stored_photo(db_session, s3_client, photos_bucket, owner)
        if use == "cover":
            diary.cover_photo_id = photo.id
        else:
            link = {"photo_id": photo.id} if use == "box" else {"source_photo_id": photo.id}
            status = "ready" if use == "box" else "processing"
            db_session.add(ReceivedPhoto(user_id=owner.id, from_name="A", status=status, **link))
        await db_session.commit()

        report = await erase_deleted(now=NOW)

        assert (report.photos.due, report.photos.held, report.photos.erased) == (0, 1, 0)
        assert await _there(db_session, Photo, photo.id)
        assert len(_keys(s3_client, photos_bucket, f"{owner.id}/")) == 3

    @pytest.mark.parametrize("change", ["back_on_an_entry", "cover"])
    async def test_a_photo_needed_again_at_the_last_moment_keeps_its_files(
        self, db_engine, db_session, diary, long_running, s3_client, photos_bucket, change
    ):
        """On the job's list, then taken into use while the job waits for its row."""
        owner = await _owner(db_session, diary)
        entry = await make_entry(db_session, diary)
        photo = await _stored_photo(db_session, s3_client, photos_bucket, owner)
        factory = async_sessionmaker(db_engine, expire_on_commit=False)
        async with factory() as other:
            if change == "back_on_an_entry":
                await other.execute(
                    update(Photo).where(Photo.id == photo.id).values(deleted_at=None)
                )
                other.add(EntryPhoto(entry_id=entry.id, photo_id=photo.id))
            else:  # its foreign key alone holds the photo's row
                await other.execute(
                    update(Diary).where(Diary.id == diary.id).values(cover_photo_id=photo.id)
                )
            await other.flush()

            job = asyncio.create_task(erase_deleted(now=NOW))
            await _until_someone_waits_for_a_lock()
            assert len(_keys(s3_client, photos_bucket, f"{owner.id}/")) == 3
            await other.commit()
        report = await asyncio.wait_for(job, 20)

        assert (report.photos.skipped, report.photos.erased) == (1, 0)
        assert await _there(db_session, Photo, photo.id)
        assert len(_keys(s3_client, photos_bucket, f"{owner.id}/")) == 3

    async def test_storage_failing_half_way_is_finished_by_the_next_run(
        self, db_session, diary, long_running, s3_client, photos_bucket
    ):
        import app.services.photos as photos

        owner = await _owner(db_session, diary)
        photo = await _stored_photo(db_session, s3_client, photos_bucket, owner)
        real, calls = photos.delete_object, []

        def second_fails(key: str) -> None:
            calls.append(key)
            if len(calls) == 2:
                raise _storage_error()
            real(key)

        with (
            patch.object(photos, "delete_object", second_fails),
            capture_logs() as logs,
            patch.object(erase, "log", structlog.get_logger()),
        ):
            report = await erase_deleted(now=NOW)

        assert (report.photos.failed, report.photos.erased) == (1, 0)
        assert await _there(db_session, Photo, photo.id), "the row must outlive its files"
        assert len(_keys(s3_client, photos_bucket, f"{owner.id}/")) == 2
        said = json.dumps(logs, default=str)
        assert str(photo.id) not in said and str(owner.id) not in said
        assert "secret-key" not in said

        assert (await erase_deleted(now=NOW)).photos.erased == 1
        assert not await _there(db_session, Photo, photo.id)
        assert _keys(s3_client, photos_bucket, f"{owner.id}/") == set()

    async def test_one_bad_photo_does_not_stop_the_rest(
        self, db_session, diary, long_running, s3_client, photos_bucket
    ):
        import app.services.photos as photos

        owner = await _owner(db_session, diary)
        bad = await _stored_photo(db_session, s3_client, photos_bucket, owner)
        for _ in range(3):
            await _stored_photo(db_session, s3_client, photos_bucket, owner)
        real = photos.delete_object

        def bad_fails(key: str) -> None:
            if str(bad.id) in key:
                raise _storage_error()
            real(key)

        with patch.object(photos, "delete_object", bad_fails):
            report = await erase_deleted(now=NOW)
        assert (report.photos.erased, report.photos.failed) == (3, 1)

    async def test_storage_down_stops_the_run(
        self, db_session, diary, long_running, s3_client, photos_bucket, monkeypatch
    ):
        import app.services.photos as photos

        monkeypatch.setattr(erase, "STOP_AFTER_FAILURES", 2)
        owner = await _owner(db_session, diary)
        for _ in range(4):
            await _stored_photo(db_session, s3_client, photos_bucket, owner)
        with patch.object(photos, "delete_object", side_effect=_storage_error()):
            report = await erase_deleted(now=NOW)
        assert report.photos.failed == 2


# ---------------------------------------------------------------------------
# Entries
# ---------------------------------------------------------------------------


class TestEntries:
    async def test_everything_on_the_entry_goes_and_its_photos_stay(
        self, client, db_session, diary, long_running, s3_client, photos_bucket
    ):
        owner = await _owner(db_session, diary)
        entry, other = await _trashed(db_session, diary), await make_entry(db_session, diary)
        photo = await _stored_photo(db_session, s3_client, photos_bucket, owner, None)
        await make_entry_photo(db_session, entry=entry, photo=photo)
        event = await make_event(db_session, entry=entry, occurred_at=START)
        spend = AiDraftSpend(user_id=owner.id, entry_id=entry.id, month="2026-11", key="k1")
        db_session.add_all(
            [
                EntryComment(entry_id=entry.id, user_id=owner.id, body="Hi"),
                EntryReaction(entry_id=entry.id, user_id=owner.id, kind="love"),
                LLMGeneration(
                    entry_id=entry.id, model="m", prompt_hash="h", status="success", mode="events"
                ),
                AiDraftJob(entry_id=entry.id, run_after=NOW),
                spend,
            ]
        )
        other.parent_entry_id = entry.id
        await db_session.commit()

        assert (await erase_deleted(now=NOW)).entries.erased == 1

        assert not await _there(db_session, Entry, entry.id)
        assert not await _there(db_session, Event, event.id)
        for model in (EntryComment, EntryReaction, LLMGeneration, AiDraftJob, EntryPhoto):
            assert await db_session.scalar(select(func.count()).select_from(model)) == 0, model
        assert await _there(db_session, Entry, other.id)
        # The month's count of AI drafts doesn't go down: deleting never refunds one.
        assert await _there(db_session, AiDraftSpend, spend.id)
        assert await _there(db_session, Photo, photo.id)
        assert len(_keys(s3_client, photos_bucket, f"{owner.id}/")) == 3

    async def test_a_photo_also_on_another_entry_or_diary_stays_on_it(
        self, client, db_session, long_running, s3_client, photos_bucket
    ):
        """Through the app: one photo on three entries, and the first one is erased."""
        auth = await register_and_login(client, "erase-shared@example.com")
        await db_session.execute(update(User).values(subscription_tier="plus"))
        await db_session.commit()
        photo_id = await upload_photo(client, auth, jpeg_with_exif())
        entries = []
        for name, count in (("One", 2), ("Two", 1)):
            diary = await client.post(
                "/v1/diaries", json={"name": name, "timezone": "UTC"}, headers=auth
            )
            url = f"/v1/diaries/{diary.json()['id']}/entries"
            for _ in range(count):
                made = await client.post(url, json={"entry_date": "2026-01-01"}, headers=auth)
                entries.append(made.json()["id"])
                r = await client.post(
                    f"/v1/entries/{entries[-1]}/photos", json={"photo_id": photo_id}, headers=auth
                )
                assert r.status_code == 201, r.text
        await client.delete(f"/v1/entries/{entries[0]}", headers=auth)

        report = await erase_deleted(now=datetime.now(tz=UTC) + timedelta(days=31))

        assert (report.entries.erased, report.photos.erased) == (1, 0)
        for entry_id in entries[1:]:
            shown = (await client.get(f"/v1/entries/{entry_id}", headers=auth)).json()
            assert [p["id"] for p in shown["photos"]] == [photo_id]
        photo = await db_session.get(Photo, uuid.UUID(photo_id))
        files = {k for k in (photo.s3_key, photo.thumbnail_s3_key, photo.display_s3_key) if k}
        assert files and files <= _keys(s3_client, photos_bucket, f"{photo.user_id}/")

    async def test_every_table_that_points_at_an_entry_or_photo_lets_it_go(self, db_session):
        """A new foreign key without ON DELETE would make every erasure fail."""
        rows = await db_session.execute(
            text(
                "SELECT conrelid::regclass::text, confdeltype::text FROM pg_constraint "
                "WHERE contype = 'f' "
                "AND confrelid IN ('entries'::regclass, 'photos'::regclass)"
            )
        )
        assert [t for t, on_delete in rows if on_delete not in ("c", "n")] == []

    async def test_a_deleted_diarys_entries_wait_for_the_diary(
        self, client, db_session, long_running
    ):
        """An admin's soft delete marks every entry of the diary: nobody threw those out."""
        auth = await register_and_login(client, "erase-diary@example.com")
        diary_id = uuid.UUID(
            (
                await client.post(
                    "/v1/diaries", json={"name": "D", "timezone": "UTC"}, headers=auth
                )
            ).json()["id"]
        )
        diary = await db_session.get(Diary, diary_id)
        entry = await _trashed(db_session, diary, 60)
        diary.deleted_at = ago(60)
        await db_session.commit()

        report = await erase_deleted(now=NOW)
        assert (report.entries.held, report.entries.erased) == (1, 0)

        # Taken out of the trash, its own trash must not go that same night.
        r = await client.post(f"/v1/diaries/{diary_id}/restore", headers=auth)
        assert r.status_code == 200, r.text
        assert (await erase_deleted(now=NOW + timedelta(days=6))).entries.erased == 0
        assert await _there(db_session, Entry, entry.id)
        assert (await erase_deleted(now=NOW + timedelta(days=8))).entries.erased == 1

    async def test_a_restore_at_the_last_moment_wins(
        self, db_engine, db_session, diary, long_running
    ):
        """The restore holds the entry when the job, which has it on its list, gets there."""
        entry = await _trashed(db_session, diary)
        factory = async_sessionmaker(db_engine, expire_on_commit=False)
        async with factory() as restoring:
            mine = await restoring.get(Entry, entry.id)
            mine.deleted_at = None
            await restoring.flush()

            job = asyncio.create_task(erase_deleted(now=NOW))
            await _until_someone_waits_for_a_lock()
            await restoring.commit()
        report = await asyncio.wait_for(job, 20)

        assert (report.entries.skipped, report.entries.erased) == (1, 0)
        assert await _there(db_session, Entry, entry.id)

    async def test_the_restore_button_wins_at_the_last_moment(
        self, client, db_session, long_running
    ):
        """The same through the app: Restore has done its work but not saved it yet."""
        auth = await register_and_login(client, "erase-button@example.com")
        diary_id = (
            await client.post("/v1/diaries", json={"name": "D", "timezone": "UTC"}, headers=auth)
        ).json()["id"]
        entry = await _trashed(db_session, await db_session.get(Diary, uuid.UUID(diary_id)))
        reached, go = asyncio.Event(), asyncio.Event()

        async def paused_get_db():
            async with get_session_factory()() as db:
                yield db
                await db.flush()
                reached.set()
                await asyncio.wait_for(go.wait(), 20)
                await db.commit()

        overrides = client._transport.app.dependency_overrides
        overrides[get_db] = paused_get_db
        try:
            restore = asyncio.create_task(
                client.post(f"/v1/entries/{entry.id}/restore", headers=auth)
            )
            await asyncio.wait_for(reached.wait(), 20)
            job = asyncio.create_task(erase_deleted(now=NOW))
            await _until_someone_waits_for_a_lock()
            go.set()
            assert (await asyncio.wait_for(restore, 20)).status_code == 200
            report = await asyncio.wait_for(job, 20)
        finally:
            go.set()
            del overrides[get_db]

        assert (report.entries.skipped, report.entries.erased) == (1, 0)
        shown = await client.get(f"/v1/entries/{entry.id}", headers=auth)
        assert shown.status_code == 200, shown.text

    async def test_a_restore_that_comes_too_late_says_not_found(
        self, client, db_session, long_running
    ):
        auth = await register_and_login(client, "erase-late@example.com")
        diary_id = (
            await client.post("/v1/diaries", json={"name": "D", "timezone": "UTC"}, headers=auth)
        ).json()["id"]
        entry = await _trashed(db_session, await db_session.get(Diary, uuid.UUID(diary_id)))
        url = f"/v1/entries/{entry.id}/restore"

        async with get_session_factory()() as erasing_it:
            await erasing_it.execute(select(Entry.id).where(Entry.id == entry.id).with_for_update())
            restore = asyncio.create_task(client.post(url, headers=auth))
            await _until_someone_waits_for_a_lock()
            await erasing_it.execute(text("DELETE FROM entries WHERE id = :id"), {"id": entry.id})
            await erasing_it.commit()

        assert (await asyncio.wait_for(restore, 20)).status_code == 404

    async def test_an_event_that_joins_meanwhile_keeps_the_entry_for_a_night(
        self, db_session, diary, long_running
    ):
        entry = await _trashed(db_session, diary)
        late = await make_event(db_session, diary_id=diary.id, occurred_at=START)
        real = erase._claims_of

        async def join_then_claims(db, entry_id, *, lock=False):
            if lock:
                await db_session.execute(
                    update(Event).where(Event.id == late.id).values(entry_id=entry_id)
                )
                await db_session.commit()
            return await real(db, entry_id, lock=lock)

        with patch.object(erase, "_claims_of", join_then_claims):
            assert (await erase_deleted(now=NOW)).entries.skipped == 1
        assert await _there(db_session, Entry, entry.id)
        assert (await erase_deleted(now=NOW)).entries.erased == 1


async def _until_someone_waits_for_a_lock() -> None:
    for _ in range(200):
        async with get_session_factory()() as db:
            waiting = await db.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE wait_event_type = 'Lock' AND datname = current_database()"
                )
            )
        if waiting:
            return
        await asyncio.sleep(0.05)
    raise AssertionError("nobody waited")


# ---------------------------------------------------------------------------
# The calendar
# ---------------------------------------------------------------------------


def _google(event_id: str = "g1", title: str = "Swim class", start: datetime = START, **more):
    end = start + timedelta(hours=1)
    return {
        "id": event_id,
        "summary": title,
        "status": "confirmed",
        "start": {"dateTime": start.isoformat()},
        "end": {"dateTime": end.isoformat()},
        **more,
    }


async def _live(db, diary) -> int:
    return await db.scalar(
        select(func.count())
        .select_from(Entry)
        .where(Entry.diary_id == diary.id, Entry.deleted_at.is_(None))
    )


async def _backfill(db, diary, events: list[dict]):
    run = BackfillRun(
        diary_id=diary.id,
        from_date=START.date() - timedelta(days=1),
        to_date=START.date() + timedelta(days=1),
        sources=["google_calendar"],
        status="running",
    )
    db.add(run)
    await db.commit()
    copies = [json.loads(json.dumps(e)) for e in events]  # ingestion edits what it is given
    with (
        patch("app.workers.backfill._fetch_events_range", AsyncMock(return_value=copies)),
        patch("asyncio.sleep", AsyncMock()),
    ):
        return await run_backfill(
            run.id, diary.id, run.from_date, run.to_date, "token", diary.timezone
        )


async def _write_and_erase(db, diary, event: dict) -> None:
    """A rule writes the entry from the calendar, the parent throws it out, 30 days pass."""
    assert (await _backfill(db, diary, [event])).entries_created == 1
    await db.execute(update(Entry).where(Entry.diary_id == diary.id).values(deleted_at=ago(31)))
    await db.commit()
    assert (await erase_deleted(now=NOW)).entries.erased == 1


class TestNotWrittenAgain:
    @pytest.mark.parametrize("source", ["user", "auto_name"])
    async def test_by_a_backfill(self, db_session, diary, long_running, source):
        await _add_rule(db_session, diary, ANYTHING, source=source)
        await _write_and_erase(db_session, diary, _google())

        for _ in range(2):  # the second finds the event stored and already checked
            assert (await _backfill(db_session, diary, [_google()])).entries_created == 0
        assert await _live(db_session, diary) == 0

    async def test_by_a_scan_or_by_applying_a_rule(self, db_session, diary, long_running):
        rule = await _add_rule(db_session, diary, ANYTHING)
        await _write_and_erase(db_session, diary, _google())

        await tasks._ingest_calendar_event(_google(), diary.id, "UTC", queue_evaluation=False)
        assert await tasks.evaluate_due_events(diary.id) == set()
        await tasks._apply_rule_backfill(str(rule.id), 80)
        assert await _live(db_session, diary) == 0

    async def test_from_a_copy_or_after_a_new_title_or_time(self, db_session, diary, long_running):
        await _add_rule(db_session, diary, ANYTHING)
        await _write_and_erase(db_session, diary, _google(iCalUID="u1"))
        later = START + timedelta(hours=3)

        again = [
            _google("copy-by-title", "swim  CLASS"),
            _google("copy-by-uid", "A lesson", iCalUID="u1"),
            _google("g1", "A new name", later),
        ]
        assert (await _backfill(db_session, diary, again)).entries_created == 0
        other = [_google("g2", "Swim class", later), _google("g3", "Party at four")]
        assert (await _backfill(db_session, diary, other)).entries_created == 2

    async def test_another_diary_is_not_affected(self, db_session, diary, long_running):
        await _add_rule(db_session, diary, ANYTHING)
        await _write_and_erase(db_session, diary, _google())
        other = await make_diary(db_session, owner=await make_user(db_session), timezone="UTC")
        other_rule = await _add_rule(db_session, other, ANYTHING)
        await tasks._ingest_calendar_event(_google(), other.id, "UTC", queue_evaluation=False)
        assert len(await tasks.evaluate_due_events(other.id)) == 1
        assert other_rule.id

    async def test_a_series_thrown_out_stays_out(self, db_session, diary, long_running):
        rule = await _add_rule(db_session, diary, ANYTHING)
        rule.options = {"recurring": "per_series", "multi_day": "per_day"}
        await db_session.commit()
        await _write_and_erase(db_session, diary, _google(recurringEventId="r1"))
        assert await db_session.scalar(select(func.count()).select_from(RuleSeriesClaim)) == 0

        week_later = _google("g1-next", start=START + timedelta(days=1), recurringEventId="r1")
        assert (await _backfill(db_session, diary, [week_later])).entries_created == 0
        assert await _live(db_session, diary) == 0

    async def test_a_single_event_under_a_series_rule_gets_its_own_entry(
        self, db_session, diary, long_running
    ):
        """No series id: a single event, whatever was erased before it."""
        rule = await _add_rule(db_session, diary, ANYTHING)
        rule.options = {"recurring": "per_series", "multi_day": "per_day"}
        await db_session.commit()
        await _write_and_erase(db_session, diary, _google())

        both = [_google(), _google("g2", "Party at four")]
        assert (await _backfill(db_session, diary, both)).entries_created == 1
        assert await db_session.scalar(select(func.count()).select_from(RuleSeriesClaim)) == 0

    async def test_the_parent_can_still_pick_it(self, client, db_session, long_running):
        auth = await register_and_login(client, "erase-pick@example.com")
        diary_id = (
            await client.post("/v1/diaries", json={"name": "D", "timezone": "UTC"}, headers=auth)
        ).json()["id"]
        diary = await db_session.get(Diary, uuid.UUID(diary_id))
        await _add_rule(db_session, diary, ANYTHING)
        await _write_and_erase(db_session, diary, _google())
        await _backfill(db_session, diary, [_google()])

        listed = (await client.get(f"/v1/diaries/{diary_id}/calendar-events", headers=auth)).json()
        assert [e["summary"] for e in listed] == ["Swim class"]
        r = await client.post(
            f"/v1/diaries/{diary_id}/entries/from-event",
            json={"event_id": listed[0]["id"]},
            headers=auth,
        )
        assert r.status_code == 201
        assert await _live(db_session, diary) == 1

    async def test_only_fingerprints_are_kept_and_they_go_with_the_diary(
        self, db_session, diary, long_running
    ):
        from app.workers.hard_delete import hard_delete_diary

        await _add_rule(db_session, diary, ANYTHING)
        await _write_and_erase(db_session, diary, _google())
        prints = list(await db_session.scalars(select(ErasedHappening.fingerprint)))
        assert len(prints) == 2  # its id, its start and title
        assert all(len(p) == 64 and int(p, 16) for p in prints)

        diary.deleted_at, diary.hard_delete_after = ago(31), ago(1)
        await db_session.commit()
        await hard_delete_diary(diary.id)
        assert await db_session.scalar(select(func.count()).select_from(ErasedHappening)) == 0


async def test_the_log_has_counts_and_no_ids(db_session, diary, long_running):
    entry = await _trashed(db_session, diary, title="A private title")
    with capture_logs() as logs, patch.object(erase, "log", structlog.get_logger()):
        await erase_deleted(now=NOW)
    said = json.dumps(logs, default=str)
    done = next(line for line in logs if line["event"] == "erase_deleted")
    assert done["entries"]["erased"] == 1
    for secret in (str(entry.id), str(diary.id), "A private title"):
        assert secret not in said
