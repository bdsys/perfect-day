"""Beat tasks: periodic dispatch jobs."""

from __future__ import annotations

import uuid

import structlog

from app.workers.celery_app import celery_app
from app.workers.utils import run_sync

log = structlog.get_logger()


@celery_app.task(name="app.workers.beat_tasks.dispatch_due_scans")
def dispatch_due_scans() -> None:
    run_sync(_dispatch_due_scans())


async def _dispatch_due_scans() -> None:

    from sqlalchemy import func, select

    from app.models import Diary, ScanJob, User
    from app.services.read_only import read_only_diary_ids
    from app.workers.tasks import scan_diary
    from app.workers.utils import db_session

    async with db_session() as db:
        now = func.now()
        result = await db.execute(
            select(Diary.id, Diary.owner_user_id, User.subscription_tier)
            .join(ScanJob, ScanJob.diary_id == Diary.id)
            .join(User, User.id == Diary.owner_user_id)
            .where(
                Diary.deleted_at.is_(None),
                # An account in its deletion grace window must not keep being scanned.
                User.deleted_at.is_(None),
                Diary.scan_enabled.is_(True),
                (ScanJob.next_scan_after.is_(None)) | (ScanJob.next_scan_after <= now),
            )
        )
        due = result.fetchall()
        # One lookup per owner, not per diary.
        read_only: dict[uuid.UUID, set[uuid.UUID]] = {}
        diary_ids = []
        for diary_id, owner_id, tier in due:
            if owner_id not in read_only:
                read_only[owner_id] = await read_only_diary_ids(db, owner_id, tier)
            if diary_id in read_only[owner_id]:
                log.info("diary_read_only_skip", diary_id=str(diary_id), where="beat")
                continue
            diary_ids.append(str(diary_id))

    log.info("dispatch_due_scans", count=len(diary_ids))
    for diary_id in diary_ids:
        scan_diary.delay(diary_id)


@celery_app.task(name="app.workers.beat_tasks.process_hard_deletes")
def process_hard_deletes() -> None:
    run_sync(_process_hard_deletes())


async def _process_hard_deletes() -> None:
    from app.workers.hard_delete import hard_delete_lock

    # Single-flight: an overlapping pass (the worker runs two at once) could move a
    # photo to an account the other pass is deleting, and lose it.
    async with hard_delete_lock(wait=False) as held:
        if not held:
            log.info("process_hard_deletes_skipped_locked")
            return
        await _run_hard_deletes()


def _failure_site(e: BaseException) -> str:
    """file:line where *e* was raised: enough to find it, with no message or values."""
    import traceback
    from pathlib import Path

    frames = traceback.extract_tb(e.__traceback__)
    if not frames:
        return "unknown"
    return f"{Path(frames[-1].filename).name}:{frames[-1].lineno}"


async def _run_hard_deletes() -> None:
    from sqlalchemy import func, select

    from app.models import Diary, User
    from app.workers.hard_delete import hard_delete_diary, hard_delete_user
    from app.workers.utils import db_session

    async with db_session() as db:
        now = func.now()

        # Diaries due for hard delete
        diary_result = await db.execute(
            select(Diary.id).where(
                Diary.hard_delete_after.is_not(None),
                Diary.hard_delete_after <= now,
            )
        )
        diary_ids = [r[0] for r in diary_result.fetchall()]

        # Users due for hard delete
        user_result = await db.execute(
            select(User.id).where(
                User.hard_delete_after.is_not(None),
                User.hard_delete_after <= now,
            )
        )
        user_ids = [r[0] for r in user_result.fetchall()]

    log.info("process_hard_deletes", diaries=len(diary_ids), users=len(user_ids))

    # One failing row must not block every deletion queued behind it, on this
    # run and on every later one.
    for diary_id in diary_ids:
        try:
            await hard_delete_diary(diary_id)
        except Exception:
            log.exception("hard_delete_diary_failed", diary_id=str(diary_id))

    for user_id in user_ids:
        try:
            await hard_delete_user(user_id)
        except Exception as e:
            # Error type and place only: a database error's text can carry row values,
            # such as a diary slug made from a child's name during a hand-over.
            log.error(
                "hard_delete_user_failed",
                user_id=str(user_id),
                error=type(e).__name__,
                where=_failure_site(e),
            )


@celery_app.task(name="app.workers.beat_tasks.erase_deleted")
def erase_deleted() -> None:
    from app.workers.erase import erase_deleted as run

    run_sync(run())


@celery_app.task(name="app.workers.beat_tasks.sweep_stuck_photo_imports")
def sweep_stuck_photo_imports() -> None:
    from app.workers.photo_imports import sweep_stuck_imports

    run_sync(sweep_stuck_imports())


@celery_app.task(name="app.workers.beat_tasks.release_lost_ai_drafts")
def release_lost_ai_drafts() -> int:
    return run_sync(_release_lost_ai_drafts())


async def _release_lost_ai_drafts() -> int:
    from app.services.ai_draft_jobs import sweep_stale_jobs
    from app.services.ai_drafts import release_lost_ai_drafts as sweep
    from app.workers.utils import db_session

    async with db_session() as db:
        released = await sweep(db)
    # Own session, after the spend release: the indicator is best-effort and
    # must never undo the quota release above.
    try:
        async with db_session() as db:
            stale_jobs = await sweep_stale_jobs(db)
        if stale_jobs:
            log.info("ai_draft_jobs_swept", count=stale_jobs)
    except Exception:
        log.warning("ai_draft_jobs_sweep_failed", exc_info=True)
    return released


@celery_app.task(name="app.workers.beat_tasks.share_entries")
def share_entries() -> None:
    run_sync(_share_entries())


async def _share_entries() -> None:
    """Row 169: the drafts that share themselves. Each in a session of its own, so one that
    fails leaves the others alone; it is looked at again in 5 minutes."""
    from datetime import UTC, datetime

    from app.services import self_share
    from app.services.email.share_notice import queue_notices
    from app.workers.utils import db_session

    async with db_session() as db:
        due = await self_share.looks_due(db)
    for entry_id in due:
        try:
            async with db_session() as db:
                did = await self_share.look_at(db, entry_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("self_share_failed", entry_id=str(entry_id), error=type(exc).__name__)
            continue
        if did is not None:
            log.info("self_share", entry_id=str(entry_id), did=did)
    async with db_session() as db:
        queued = await queue_notices(db, datetime.now(UTC))
    if queued:
        log.info("self_share_emails", queued=queued)


@celery_app.task(name="app.workers.beat_tasks.retry_ai_catch_up")
def retry_ai_catch_up() -> None:
    run_sync(_retry_ai_catch_up())


async def _retry_ai_catch_up() -> None:
    from app.services.ai_catch_up import retry_missed
    from app.workers.utils import db_session

    async with db_session() as db:
        await retry_missed(db)


@celery_app.task(name="app.workers.beat_tasks.sweep_orphaned_photos")
def sweep_orphaned_photos() -> None:
    run_sync(_sweep_orphaned_photos())


async def _sweep_orphaned_photos() -> int:
    """Delete unfinalized Photo rows older than 24h and stray tmp/ objects."""
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select

    from app.core.config import get_settings
    from app.core.dependencies import get_s3
    from app.models import Photo
    from app.workers.utils import db_session

    settings = get_settings()
    s3 = get_s3()
    cutoff = datetime.now(tz=UTC) - timedelta(hours=24)
    bucket = settings.s3_bucket_photos

    deleted = 0
    async with db_session() as db:
        result = await db.execute(
            select(Photo).where(
                Photo.finalized_at.is_(None),
                Photo.created_at < cutoff,
            )
        )
        for photo in result.scalars().all():
            # Best-effort delete of any tmp object for this photo
            tmp_key = f"tmp/{photo.user_id}/{photo.id}"
            try:
                s3.delete_object(Bucket=bucket, Key=tmp_key)
            except Exception:  # noqa: BLE001
                pass
            await db.delete(photo)
            deleted += 1

    # Reconcile tmp/ prefix: anything older than 24h with no row gets deleted
    try:
        paginator = s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=bucket, Prefix="tmp/"):
            for obj in page.get("Contents", []):
                if obj["LastModified"].replace(tzinfo=UTC) < cutoff:
                    try:
                        s3.delete_object(Bucket=bucket, Key=obj["Key"])
                        deleted += 1
                    except Exception:  # noqa: BLE001
                        pass
    except Exception:  # noqa: BLE001
        pass

    log.info("sweep_orphaned_photos", deleted=deleted)
    await create_missing_display_copies()
    return deleted


async def create_missing_display_copies(limit: int = 20) -> int:
    """Give HEIC/HEIF photos that lack a JPEG display copy one. Returns how many were made."""
    import asyncio
    from functools import partial

    from sqlalchemy import func, select, update

    from app.core.photo_crypto import PURPOSE_DISPLAY, decrypt_stream, encrypt_stream, unwrap_dek
    from app.models import Photo
    from app.services.photos import (
        delete_object,
        get_object_bytes,
        make_display_jpeg,
        put_object_bytes,
    )
    from app.workers.utils import db_session

    loop = asyncio.get_running_loop()
    made = 0
    async with db_session() as db:
        photos = (
            (
                await db.execute(
                    select(Photo)
                    .where(
                        Photo.mime_type.in_(["image/heic", "image/heif"]),
                        Photo.display_s3_key.is_(None),
                        Photo.finalized_at.is_not(None),
                        Photo.deleted_at.is_(None),
                        Photo.dek_ciphertext.is_not(None),
                    )
                    .order_by(Photo.display_attempted_at.asc().nulls_first(), Photo.created_at)
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
        for photo in photos:
            # Stamped on every attempt so a failing photo goes behind untried ones.
            photo.display_attempted_at = func.now()
            owner_id = photo.user_id
            try:
                dek = unwrap_dek(photo.dek_ciphertext, owner_id)
                key = f"{owner_id}/{photo.id}_display.enc"

                def _build(photo=photo, dek=dek, key=key) -> bool:
                    original = decrypt_stream(get_object_bytes(photo.s3_key), dek)
                    jpeg = make_display_jpeg(original, photo.mime_type)
                    if jpeg is None:
                        return False
                    put_object_bytes(key, encrypt_stream(jpeg, dek, PURPOSE_DISPLAY))
                    return True

                if await loop.run_in_executor(None, _build):
                    # Only if the photo is still where it was read. A hand-over at an
                    # account deletion may have moved it to another owner meanwhile
                    # (workers/handover.py); a key under the old owner's prefix would
                    # be scrubbed with that account. The copy made here is then left
                    # for that scrub, and the next sweep makes one for the new owner.
                    written = await db.execute(
                        update(Photo)
                        .where(
                            Photo.id == photo.id,
                            Photo.user_id == owner_id,
                            Photo.display_s3_key.is_(None),
                        )
                        .values(display_s3_key=key)
                        .execution_options(synchronize_session=False)
                    )
                    if written.rowcount == 1:  # type: ignore[attr-defined]
                        made += 1
                    else:
                        log.info("display_copy_photo_moved", photo_id=str(photo.id))
                        # The old owner's scrub may already have run: remove the copy
                        # made here ourselves, unless another sweep stored this very
                        # key on the row first.
                        current = (
                            await db.execute(
                                select(Photo.display_s3_key).where(Photo.id == photo.id)
                            )
                        ).scalar_one_or_none()
                        if current != key:
                            await loop.run_in_executor(None, partial(delete_object, key))
            except Exception:  # noqa: BLE001 — one bad photo must not stop the rest
                log.warning("display_copy_failed", photo_id=str(photo.id))
    log.info("create_missing_display_copies", made=made)
    return made


@celery_app.task(name="app.workers.beat_tasks.clear_old_food_notes")
def clear_old_food_notes() -> None:
    run_sync(_clear_old_food_notes())


async def _clear_old_food_notes() -> None:
    from app.services.parties import clear_old_food_notes
    from app.workers.utils import db_session

    async with db_session() as db:
        cleared = await clear_old_food_notes(db)
    log.info("clear_old_food_notes", count=cleared)


@celery_app.task(name="app.workers.beat_tasks.clear_old_message_ips")
def clear_old_message_ips() -> None:
    run_sync(_clear_old_message_ips())


async def _clear_old_message_ips() -> None:
    from datetime import UTC, datetime

    from app.core.config import get_settings
    from app.services.developer_messages import clear_old_message_ips
    from app.workers.log_retention import retention_days
    from app.workers.utils import db_session

    days = retention_days(get_settings().log_retention_days)
    async with db_session() as db:
        cleared = await clear_old_message_ips(db, datetime.now(UTC), days)
    log.info("clear_old_message_ips", count=cleared, days=days)


@celery_app.task(name="app.workers.beat_tasks.delete_expired_sessions")
def delete_expired_sessions() -> None:
    run_sync(_delete_expired_sessions())


async def _delete_expired_sessions() -> None:
    from datetime import UTC, datetime

    from app.services.session_cleanup import delete_expired_sessions
    from app.workers.utils import db_session

    async with db_session() as db:
        deleted = await delete_expired_sessions(db, datetime.now(UTC))
    log.info("delete_expired_sessions", count=deleted)


@celery_app.task(name="app.workers.beat_tasks.prune_taken_back")
def prune_taken_back() -> None:
    run_sync(_prune_taken_back())


async def _prune_taken_back() -> None:
    from datetime import UTC, datetime

    from app.services import taken_back
    from app.workers.utils import db_session

    async with db_session() as db:
        deleted = await taken_back.prune(db, datetime.now(UTC))
    log.info("prune_taken_back", count=deleted)


@celery_app.task(name="app.workers.beat_tasks.delete_old_scan_runs")
def delete_old_scan_runs() -> None:
    run_sync(_delete_old_scan_runs())


async def _delete_old_scan_runs() -> None:
    from datetime import UTC, datetime

    from app.services.scan_cleanup import delete_old_scan_runs
    from app.workers.utils import db_session

    async with db_session() as db:
        deleted = await delete_old_scan_runs(db, datetime.now(UTC))
    log.info("delete_old_scan_runs", count=deleted)


@celery_app.task(name="app.workers.beat_tasks.sweep_guest_photos")
def sweep_guest_photos() -> None:
    run_sync(_sweep_guest_photos())


async def _sweep_guest_photos() -> None:
    from app.services.guest_photos import sweep
    from app.services.photo_shares import sweep_received_photos
    from app.workers.utils import db_session

    first_error: Exception | None = None
    try:
        async with db_session() as db:
            done = await sweep(db)
        log.info("sweep_guest_photos", **done)
    except Exception as exc:  # the received sweep still runs; this is raised after it
        log.exception("sweep_guest_photos_failed")
        first_error = exc
    # Sent photos (row 72) share the re-encode lock, so they share this sweep too.
    async with db_session() as db:
        received = await sweep_received_photos(db)
    log.info("sweep_received_photos", **received)
    if first_error is not None:
        raise first_error


# The admin panel's Beat check (tracker row 62): beat schedules this every 5 minutes and
# a worker runs it, so a fresh key means both are alive. The panel calls it stale after
# 15 minutes. Same key as app.admin.sources.HEARTBEAT_KEY.
HEARTBEAT_KEY = "admin:beat_heartbeat"


@celery_app.task(name="app.workers.beat_tasks.heartbeat")
def heartbeat() -> None:
    from datetime import UTC, datetime

    import redis

    from app.core.config import get_settings

    client = redis.Redis.from_url(get_settings().redis_url)
    try:
        client.set(HEARTBEAT_KEY, datetime.now(UTC).isoformat(), ex=86400)
    finally:
        client.close()
