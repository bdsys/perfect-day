"""Make the recipient's own copy of a sent photo (tracker row 72).

The sender's original is decrypted, re-made as a clean JPEG with no metadata (no GPS, no
camera details), and stored as a new Photo owned by the recipient, under their own key.
A photo the re-encode can't read falls back to the stored display copy (made for HEIC).
Re-encodes share the guest photos' Redis lock, so only one runs at a time on the NUC.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from datetime import datetime

import structlog
from botocore.exceptions import ClientError
from cryptography.exceptions import InvalidTag
from sqlalchemy import select, update

from app.core.auth import deletion_state
from app.core.photo_crypto import PURPOSE_DISPLAY, PURPOSE_FULL, decrypt_stream, unwrap_dek
from app.services.guest_photos import reencode_guest_photo
from app.services.photo_ingest import UnsupportedPhoto, ingest_photo
from app.services.photos import get_object_bytes
from app.workers.celery_app import celery_app
from app.workers.guest_photos import (
    _RELEASE,
    BUSY_RETRY_SECONDS,
    REENCODE_LOCK_KEY,
    REENCODE_LOCK_TTL_MS,
    ReencodeBusy,
)
from app.workers.utils import run_sync

log = structlog.get_logger()

__all__ = ["ReencodeBusy", "copy_shared_photo", "copy_shared_photo_now", "queue_copy"]


@celery_app.task(name="app.workers.shared_photos.copy_shared_photo", bind=True, max_retries=None)
def copy_shared_photo(self, received_photo_id: str) -> None:
    try:
        run_sync(copy_shared_photo_now(uuid.UUID(received_photo_id)))
    except ReencodeBusy:
        raise self.retry(countdown=BUSY_RETRY_SECONDS) from None


def queue_copy(received_photo_id: uuid.UUID | str) -> None:
    """Queue copy_shared_photo; a queue outage is logged, and the sweep re-queues later."""
    try:
        copy_shared_photo.delay(str(received_photo_id))
    except Exception:
        log.exception("shared_photo_queue_failed", received_photo_id=str(received_photo_id))


@dataclass(frozen=True)
class _Source:
    user_id: uuid.UUID
    s3_key: str
    display_s3_key: str | None
    dek_ciphertext: bytes
    taken_at: datetime | None


class _Unusable(Exception):
    """The source can never become a copy: gone, undecryptable, or not a readable picture."""


def _read(key: str, dek: bytes, purpose: bytes) -> bytes:
    try:
        return decrypt_stream(get_object_bytes(key), dek, purpose)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            raise _Unusable from exc
        raise  # storage trouble: the row stays processing and the sweep re-queues it
    except (LookupError, ValueError, InvalidTag) as exc:
        raise _Unusable from exc


def _decode(src: _Source) -> tuple[bytes, datetime | None]:
    """Decrypt and re-encode the source (sync; run under the lock)."""
    try:
        dek = unwrap_dek(src.dek_ciphertext, src.user_id)
    except (ValueError, InvalidTag) as exc:
        raise _Unusable from exc
    data = _read(src.s3_key, dek, PURPOSE_FULL)
    try:
        jpeg, taken_at = reencode_guest_photo(data)
    except (UnsupportedPhoto, ValueError) as exc:
        if src.display_s3_key is None:
            raise _Unusable from exc
        del data
        display = _read(src.display_s3_key, dek, PURPOSE_DISPLAY)
        try:
            jpeg, taken_at = reencode_guest_photo(display)
        except (UnsupportedPhoto, ValueError) as exc2:
            raise _Unusable from exc2
    # The source's row first: there the time was read in its diary's or its owner's zone.
    return jpeg, src.taken_at or taken_at


async def _source_of(received_photo_id: uuid.UUID) -> tuple[str | None, _Source | None]:
    """The row's status and its source photo (None if gone or never finalized)."""
    from app.models import Photo, ReceivedPhoto
    from app.workers.utils import db_session

    async with db_session() as db:
        row = await db.get(ReceivedPhoto, received_photo_id)
        if row is None:
            return None, None
        photo = await db.get(Photo, row.source_photo_id) if row.source_photo_id else None
        if photo is None or photo.dek_ciphertext is None:
            return row.status, None
        return row.status, _Source(
            user_id=photo.user_id,
            s3_key=photo.s3_key,
            display_s3_key=photo.display_s3_key,
            dek_ciphertext=photo.dek_ciphertext,
            taken_at=photo.taken_at,
        )


async def _status(received_photo_id: uuid.UUID) -> str | None:
    from app.models import ReceivedPhoto
    from app.workers.utils import db_session

    async with db_session() as db:
        return await db.scalar(
            select(ReceivedPhoto.status).where(ReceivedPhoto.id == received_photo_id)
        )


async def _count_attempt(received_photo_id: uuid.UUID) -> None:
    from app.models import ReceivedPhoto
    from app.workers.utils import db_session

    async with db_session() as db:
        await db.execute(
            update(ReceivedPhoto)
            .where(ReceivedPhoto.id == received_photo_id)
            .values(attempts=ReceivedPhoto.attempts + 1)
        )


async def _mark_failed(received_photo_id: uuid.UUID) -> None:
    from app.models import ReceivedPhoto
    from app.workers.utils import db_session

    async with db_session() as db:
        await db.execute(
            update(ReceivedPhoto)
            .where(ReceivedPhoto.id == received_photo_id, ReceivedPhoto.status == "processing")
            .values(status="failed")
        )
    log.info("shared_photo_failed", received_photo_id=str(received_photo_id))


async def _store(received_photo_id: uuid.UUID, jpeg: bytes, taken_at: datetime | None) -> None:
    """Store the copy under the recipient, unless the row went away meanwhile."""
    from app.models import ReceivedPhoto, User
    from app.workers.utils import db_session

    async with db_session() as db:
        row = (
            await db.execute(
                select(ReceivedPhoto).where(ReceivedPhoto.id == received_photo_id).with_for_update()
            )
        ).scalar_one_or_none()
        if row is None or row.status != "processing":
            return
        owner = await db.get(User, row.user_id)
        if owner is None or deletion_state(owner) != "active":
            # Being deleted or blocked: storing now could outlive the account's scrub.
            return
        photo = await ingest_photo(
            db,
            owner=owner,
            data=jpeg,
            source="shared",
            # Checked when the link was opened (claim_share). Refused here, the photo would be
            # lost: the link works only once.
            storage_of=None,
            taken_at_fallback=taken_at,
        )
        row.photo_id = photo.id
        row.status = "ready"
    log.info("shared_photo_ready", received_photo_id=str(received_photo_id))


async def copy_shared_photo_now(received_photo_id: uuid.UUID) -> None:
    """Turn a `processing` received photo into `ready` (or `failed`). Safe to run twice.

    Raises ReencodeBusy when another worker holds the re-encode lock.
    """
    from app.core.dependencies import get_redis

    status, src = await _source_of(received_photo_id)
    if status != "processing":
        return
    if src is None:
        await _mark_failed(received_photo_id)
        return

    redis = get_redis()
    token = uuid.uuid4().hex
    if not await redis.set(REENCODE_LOCK_KEY, token, nx=True, px=REENCODE_LOCK_TTL_MS):
        raise ReencodeBusy
    loop = asyncio.get_running_loop()
    try:
        # Read again under the lock: a duplicate (the sweep re-queues stuck rows) may have
        # waited here while the first job finished.
        if await _status(received_photo_id) != "processing":
            return
        # Counted before the decode: one that kills this worker never reports back.
        await _count_attempt(received_photo_id)
        try:
            jpeg, taken_at = await loop.run_in_executor(None, _decode, src)
        except _Unusable:
            await _mark_failed(received_photo_id)
            return
        # Stored before the lock goes, so a duplicate waiting for it reads `ready` above.
        await _store(received_photo_id, jpeg, taken_at)
    finally:
        await redis.eval(_RELEASE, 1, REENCODE_LOCK_KEY, token)
