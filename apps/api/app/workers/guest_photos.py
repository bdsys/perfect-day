"""Re-encode guest photos: decrypt the upload, make a clean JPEG and thumbnail, store them.

Only one re-encode runs at a time across every worker (Redis lock `guest-photo-reencode`):
the NUC has two worker slots and 8 GB shared with other services, and one re-encode can
take a lot. Measured peaks (2026-12-01): a 60 MP RGBA PNG about 650 MB; a baseline JPEG
that draft() cannot reduce (just under 8192 px a side, about 67 MP) about 450 MB; a
progressive JPEG at the sample cap (24 MP RGB, 18 MP CMYK) about 230-270 MB. A task that
finds the lock held retries in 5 seconds, for as long as it takes; the stuck-row sweep
re-queues anything lost.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, tzinfo

import structlog
from botocore.exceptions import ClientError
from cryptography.exceptions import InvalidTag
from sqlalchemy import select, update

from app.services.guest_photos import (
    delete_guest_objects,
    load_upload,
    reencode_guest_photo,
    store_outputs,
)
from app.services.photo_ingest import UnsupportedPhoto
from app.services.photos import delete_object, generate_thumbnail
from app.workers.celery_app import celery_app
from app.workers.utils import run_sync

log = structlog.get_logger()

REENCODE_LOCK_KEY = "guest-photo-reencode"
# Longer than any decode, even on a NUC that is swapping; shorter than the 15-minute
# stuck sweep. Never renewed: a worker that died frees it within this time.
REENCODE_LOCK_TTL_MS = 600_000
BUSY_RETRY_SECONDS = 5

# Delete the lock only if this worker still holds it (its TTL may have run out and
# another worker taken it since).
_RELEASE = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
end
return 0
"""


class ReencodeBusy(Exception):  # noqa: N818 — a state, not an error
    """Another worker is re-encoding a guest photo; try again shortly."""


@celery_app.task(name="app.workers.guest_photos.process_guest_photo", bind=True, max_retries=None)
def process_guest_photo(self, guest_photo_id: str) -> None:
    try:
        run_sync(process_guest_photo_now(uuid.UUID(guest_photo_id)))
    except ReencodeBusy:
        raise self.retry(countdown=BUSY_RETRY_SECONDS) from None


def queue_guest_photo(guest_photo_id: uuid.UUID | str) -> None:
    """Queue process_guest_photo; a queue outage is logged, never raised to the guest.
    The stuck-row sweep re-queues the photo later."""
    try:
        process_guest_photo.delay(str(guest_photo_id))
    except Exception:
        log.exception("guest_photo_queue_failed", guest_photo_id=str(guest_photo_id))


class _Unusable(Exception):
    """The upload can never become a photo: not a picture, or unreadable."""


def _decode(gp, zone: tzinfo | None = None) -> tuple[bytes, bytes, datetime | None]:
    """Fetch, decrypt and re-encode the upload (sync; run under the lock). *zone* is the
    diary's, for a picture that doesn't name its own."""
    try:
        data = load_upload(gp)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            raise _Unusable from exc
        raise  # storage trouble: the row stays processing and the sweep re-queues it
    except (LookupError, ValueError, InvalidTag) as exc:  # gone, or does not decrypt
        raise _Unusable from exc
    try:
        jpeg, taken_at = reencode_guest_photo(data, zone)
        del data
        thumb = generate_thumbnail(jpeg, "image/jpeg")
    except (UnsupportedPhoto, ValueError) as exc:
        raise _Unusable from exc
    return jpeg, thumb, taken_at


async def _load(guest_photo_id: uuid.UUID):
    from app.models import GuestPhoto
    from app.workers.utils import db_session

    async with db_session() as db:
        return (
            await db.execute(select(GuestPhoto).where(GuestPhoto.id == guest_photo_id))
        ).scalar_one_or_none()


async def _zone_of_diary(diary_id: uuid.UUID) -> tzinfo:
    from app.models import Diary
    from app.services.last_looked import diary_zone
    from app.workers.utils import db_session

    async with db_session() as db:
        name = await db.scalar(select(Diary.timezone).where(Diary.id == diary_id))
    return diary_zone(name or "")


async def _count_attempt(guest_photo_id: uuid.UUID) -> None:
    from app.models import GuestPhoto
    from app.workers.utils import db_session

    async with db_session() as db:
        await db.execute(
            update(GuestPhoto)
            .where(GuestPhoto.id == guest_photo_id)
            .values(attempts=GuestPhoto.attempts + 1)
        )


async def _mark_failed(guest_photo_id: uuid.UUID) -> None:
    from app.models import GuestPhoto
    from app.workers.utils import db_session

    loop = asyncio.get_running_loop()
    async with db_session() as db:
        gp = (
            await db.execute(
                select(GuestPhoto).where(GuestPhoto.id == guest_photo_id).with_for_update()
            )
        ).scalar_one_or_none()
        if gp is None or gp.status != "processing":
            return
        # Before the row changes: if this fails, the row still names the object.
        await loop.run_in_executor(None, delete_guest_objects, gp)
        gp.upload_s3_key = None
        gp.status = "failed"
    log.info("guest_photo_failed", guest_photo_id=str(guest_photo_id))


async def _mark_ready(
    guest_photo_id: uuid.UUID, keys: tuple[str, str], size: int, taken_at: datetime | None
) -> None:
    from app.models import GuestPhoto
    from app.workers.utils import db_session

    loop = asyncio.get_running_loop()
    async with db_session() as db:
        gp = (
            await db.execute(
                select(GuestPhoto).where(GuestPhoto.id == guest_photo_id).with_for_update()
            )
        ).scalar_one_or_none()
        if gp is None or gp.status != "processing":
            # Deleted (or finished by another run) while this one decoded: the objects
            # just stored belong to nobody unless the row names them.
            if gp is None or gp.s3_key not in keys:
                for key in keys:
                    await loop.run_in_executor(None, delete_object, key)
            return
        gp.s3_key, gp.thumbnail_s3_key = keys
        gp.bytes = size
        gp.taken_at = taken_at
        gp.status = "ready"
        upload_key = gp.upload_s3_key
    # Committed as ready with the upload still named; delete it, then forget it. A crash
    # in between leaves the key on the row, so the 30-day sweep still finds the object.
    if upload_key:
        await loop.run_in_executor(None, delete_object, upload_key)
        async with db_session() as db:
            gp = (
                await db.execute(select(GuestPhoto).where(GuestPhoto.id == guest_photo_id))
            ).scalar_one_or_none()
            if gp is not None and gp.upload_s3_key == upload_key:
                gp.upload_s3_key = None


async def process_guest_photo_now(guest_photo_id: uuid.UUID) -> None:
    """Turn a `processing` upload into a `ready` photo, or `failed`. Safe to run twice.

    Raises ReencodeBusy when another worker holds the re-encode lock.
    """
    from app.core.dependencies import get_redis

    gp = await _load(guest_photo_id)
    if gp is None or gp.status != "processing":
        return

    zone = await _zone_of_diary(gp.diary_id)
    redis = get_redis()
    token = uuid.uuid4().hex
    if not await redis.set(REENCODE_LOCK_KEY, token, nx=True, px=REENCODE_LOCK_TTL_MS):
        raise ReencodeBusy
    loop = asyncio.get_running_loop()
    try:
        # Counted before the decode: one that kills this worker never reports back, and
        # the sweep gives up on the photo after MAX_DECODE_ATTEMPTS of them.
        await _count_attempt(guest_photo_id)
        try:
            jpeg, thumb, taken_at = await loop.run_in_executor(None, _decode, gp, zone)
        except _Unusable:
            await _mark_failed(guest_photo_id)
            return
    finally:
        await redis.eval(_RELEASE, 1, REENCODE_LOCK_KEY, token)

    keys = await loop.run_in_executor(None, store_outputs, gp, jpeg, thumb)
    await _mark_ready(guest_photo_id, keys, len(jpeg), taken_at)
    log.info("guest_photo_ready", guest_photo_id=str(guest_photo_id))
