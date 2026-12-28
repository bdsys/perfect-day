"""Turn image bytes into an encrypted, finalized Photo row.

Used by the upload endpoint and (later) the Google Photos import worker, so it
takes no request objects and never commits: the caller owns the transaction.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, tzinfo
from functools import partial
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.photo_crypto import (
    PURPOSE_DISPLAY,
    PURPOSE_THUMB,
    encrypt_stream,
    generate_dek,
    wrap_dek,
)
from app.models import NotificationPreferences, Photo, User
from app.services.photos import (
    ALLOWED_MIME,
    delete_object,
    detect_mime,
    generate_thumbnail,
    make_display_jpeg,
    parse_exif,
    put_object_bytes,
    too_many_pixels,
)
from app.services.storage import ensure_storage_room

log = structlog.get_logger()


class UnsupportedPhoto(Exception):  # noqa: N818 — named by the task interface
    """The bytes are not an allowed image type."""


class PhotoAlreadyStored(Exception):  # noqa: N818 — named by the task interface
    """The owner has this photo: the same fingerprint, or the same source and external id."""


def _zone_named(name: str | None) -> ZoneInfo | None:
    try:
        return ZoneInfo(name) if name else None
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


async def photo_zone(
    db: AsyncSession, user_id: uuid.UUID, diary_timezone: str | None = None
) -> ZoneInfo | None:
    """The zone to read a photo's time in when the file doesn't name one: the diary's, for a
    photo that goes into a diary, else the one saved for the person (their browser's). None
    if neither is known."""
    zone = _zone_named(diary_timezone)
    if zone is not None:
        return zone
    saved = select(NotificationPreferences.timezone).where(
        NotificationPreferences.user_id == user_id
    )
    return _zone_named(await db.scalar(saved))


async def ingest_photo(
    db: AsyncSession,
    *,
    owner: User,
    data: bytes,
    source: Literal["upload", "google_photos", "guest", "shared"],
    storage_of: User | None,
    external_id: str | None = None,
    taken_at_fallback: datetime | None = None,
    zone: tzinfo | None = None,
    fingerprint: bytes | None = None,
) -> Photo:
    """Validate, thumbnail, encrypt and store *data*; add a finalized Photo.

    *storage_of* is whose plan must have room: the diary's owner for a photo going onto an
    entry, else the *owner* of the library. None only where the caller has checked already.
    Without room it raises the 403 ``tier_limit`` and nothing stays stored. With room, that
    account's row is locked until the caller commits.

    *zone* (`photo_zone`) is what the photo's own time is read in when the file names no
    zone. *taken_at_fallback* is for a file with no time at all.

    *fingerprint* is for a file the *owner* uploaded themself, and no other source: it is what
    the same photo is recognised by later. Raises PhotoAlreadyStored, with nothing stored, when
    the owner already has the photo; one being added at this moment is waited for.
    """
    mime = detect_mime(data[:32])
    if mime not in ALLOWED_MIME:
        raise UnsupportedPhoto(mime or "unknown")
    if too_many_pixels(data):
        # Refused, not stored: every later view of it would decode it at full size (row 52).
        raise UnsupportedPhoto(mime)

    if storage_of is not None:
        # Before the work and the store; the check that decides is below, under the lock.
        await ensure_storage_room(db, storage_of, len(data), lock=False)

    loop = asyncio.get_running_loop()
    exif = parse_exif(data, zone)
    try:
        thumb = await loop.run_in_executor(None, lambda: generate_thumbnail(data, mime))
    except ValueError:
        thumb = b""  # non-fatal: store without a thumbnail

    photo_id = uuid.uuid4()
    try:
        display = await loop.run_in_executor(None, lambda: make_display_jpeg(data, mime))
    except ValueError as exc:
        display = None  # non-fatal: the backfill sweep retries
        # Class only: exception text can carry file content or paths.
        log.warning("display_copy_failed", photo_id=str(photo_id), error_class=type(exc).__name__)

    dek = generate_dek()
    wrapped = wrap_dek(dek, owner.id)
    enc_full = await loop.run_in_executor(None, lambda: encrypt_stream(data, dek))
    enc_thumb = (
        await loop.run_in_executor(None, lambda: encrypt_stream(thumb, dek, PURPOSE_THUMB))
        if thumb
        else None
    )

    enc_display = (
        await loop.run_in_executor(None, lambda: encrypt_stream(display, dek, PURPOSE_DISPLAY))
        if display
        else None
    )

    full_key = f"{owner.id}/{photo_id}.enc"
    thumb_key = f"{owner.id}/{photo_id}_thumb.enc"
    display_key = f"{owner.id}/{photo_id}_display.enc"
    stored: list[str] = []
    try:
        await loop.run_in_executor(None, lambda: put_object_bytes(full_key, enc_full))
        stored.append(full_key)
        if enc_thumb:
            await loop.run_in_executor(None, lambda: put_object_bytes(thumb_key, enc_thumb))
            stored.append(thumb_key)
        if enc_display:
            await loop.run_in_executor(None, lambda: put_object_bytes(display_key, enc_display))
            stored.append(display_key)
        if storage_of is not None:
            await ensure_storage_room(db, storage_of, len(data))
        # ON CONFLICT, not an error to catch: PostgreSQL writes the values of a refused
        # duplicate into its own log, and the fingerprint must never be in a log.
        photo = (
            await db.execute(
                insert(Photo)
                .values(
                    id=photo_id,
                    user_id=owner.id,
                    s3_key=full_key,
                    mime_type=mime,
                    bytes=len(data),
                    taken_at=exif.get("taken_at") or taken_at_fallback,
                    lat=exif.get("lat"),
                    lon=exif.get("lon"),
                    source=source,
                    external_id=external_id,
                    thumbnail_s3_key=thumb_key if enc_thumb else None,
                    display_s3_key=display_key if enc_display else None,
                    dek_ciphertext=wrapped,
                    finalized_at=datetime.now(tz=UTC),
                    fingerprint=fingerprint,
                )
                .on_conflict_do_nothing()
                .returning(Photo)
            )
        ).scalar_one_or_none()
        if photo is None:
            raise PhotoAlreadyStored
    except Exception:
        for key in stored:  # don't leave orphans behind a failed row
            try:
                await loop.run_in_executor(None, partial(delete_object, key))
            except Exception:  # noqa: BLE001, S110 — the orphan sweeper is the backstop
                pass
        raise
    return photo
