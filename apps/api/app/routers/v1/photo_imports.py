"""Picking photos from Google Photos onto an entry (item 14), or into the library only (row 110).

Starting an import creates a Google Photos Picker session and queues the
``process_photo_import`` worker, which polls Google and copies the picks into
the caller's own library. The page only reads the import's outcome; the
worker finishes without it.

Responses never carry Google tokens or media URLs.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

import structlog
from fastapi import APIRouter, Depends, HTTPException
from fastapi import status as http_status
from pydantic import BaseModel
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models import PhotoImport, User
from app.services import google_photos
from app.services.google_photos import (
    GoogleAuthError,
    GoogleError,
    GoogleSetupError,
    GoogleUnavailable,
)
from app.services.photo_limits import ensure_photo_room, photo_room
from app.services.read_only import ensure_diary_writable
from app.services.storage import ensure_storage_room

logger = logging.getLogger(__name__)
router = APIRouter(tags=["photo-imports"])

MAX_PICK = 50
# Picks one person may leave waiting; each asks Google every few seconds until it times out,
# and two workers do everything. More than a parent needs (a couple of entries, a second try),
# few enough that opening the picker over and over can't fill the queue.
MAX_WAITING = 5
# Used only if Google's session carries neither expireTime nor timeoutIn.
FALLBACK_SESSION_LIFETIME = timedelta(hours=1)


class PhotoImportCreated(BaseModel):
    id: uuid.UUID
    picker_uri: str
    status: str


class PhotoImportOut(BaseModel):
    id: uuid.UUID
    entry_id: uuid.UUID | None  # None: picked on the Photos page, into the library only
    status: str
    added_count: int
    already_there: int  # row 113: picks that were already on the entry
    skipped_videos: int
    failed_names: list[str]
    over_limit: int  # row 116: picks the plan's photo limit left out
    over_storage: int  # picks left out because the photo storage is full


def _out(imp: PhotoImport) -> PhotoImportOut:
    return PhotoImportOut(
        id=imp.id,
        entry_id=imp.entry_id,
        status=imp.status,
        added_count=imp.added_count,
        already_there=imp.already_there,
        skipped_videos=imp.skipped_videos,
        failed_names=list(imp.failed_names or []),
        over_limit=imp.over_limit,
        over_storage=imp.over_storage,
    )


async def _own_import(import_id: uuid.UUID, user: User, db: AsyncSession) -> PhotoImport:
    imp = (
        await db.execute(
            select(PhotoImport).where(PhotoImport.id == import_id, PhotoImport.user_id == user.id)
        )
    ).scalar_one_or_none()
    if imp is None:
        raise HTTPException(status_code=404, detail="not_found")
    return imp


async def _picker_access_token(user: User, db: AsyncSession) -> str:
    """The caller's fresh Google access token for the picker, or 409/503."""
    from app.workers.photo_imports import access_token_for

    try:
        return await access_token_for(db, user.id)
    except GoogleAuthError:
        raise HTTPException(status_code=409, detail="photos_not_connected") from None
    except GoogleUnavailable:
        raise HTTPException(status_code=503, detail="google_unavailable") from None


@router.post(
    "/entries/{entry_id}/photo-imports",
    status_code=http_status.HTTP_201_CREATED,
    response_model=PhotoImportCreated,
)
async def create_photo_import(
    entry_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PhotoImportCreated:
    from app.routers.v1.entries import _get_entry_or_404

    _, diary, _ = await _get_entry_or_404(
        entry_id, user, db, require_editor=True
    )  # 403 for viewers
    await ensure_diary_writable(db, diary)
    # The plan is the diary owner's, whoever imports. A full entry cannot start an import.
    # No row lock: it would be held across the calls to Google below.
    owner = await db.get(User, diary.owner_user_id)
    assert owner is not None
    await ensure_photo_room(db, entry_id, owner, lock=False)
    await ensure_storage_room(db, owner, 1, lock=False)
    room = await photo_room(db, entry_id, owner, lock=False)
    return await _start_import(
        user, db, entry_id, MAX_PICK if room is None else min(MAX_PICK, room)
    )


@router.post(
    "/photo-imports",
    status_code=http_status.HTTP_201_CREATED,
    response_model=PhotoImportCreated,
)
async def create_library_photo_import(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PhotoImportCreated:
    """Pick from Google Photos into the caller's library, onto no entry (row 110).

    The per-entry limit applies when a library photo is later added to an entry; here only
    the plan's photo storage counts.
    """
    await ensure_storage_room(db, user, 1, lock=False)
    return await _start_import(user, db, None, MAX_PICK)


async def _start_import(
    user: User, db: AsyncSession, entry_id: uuid.UUID | None, max_items: int
) -> PhotoImportCreated:
    """Open a Google picker session for *user*, record the import and queue its worker."""
    from app.workers.photo_imports import poll_countdown
    from app.workers.tasks import process_photo_import

    token = await _picker_access_token(user, db)

    client = google_photos.GooglePhotosClient(token)
    try:
        session = await client.create_session(max_items=max_items)
    except GoogleAuthError:
        raise HTTPException(status_code=409, detail="photos_not_connected") from None
    except GoogleSetupError:
        # The app's Google Cloud project, not this parent's connection.
        raise HTTPException(status_code=503, detail="google_photos_not_enabled") from None
    except GoogleUnavailable:
        raise HTTPException(status_code=503, detail="google_unavailable") from None
    except GoogleError:
        raise HTTPException(status_code=502, detail="google_error") from None

    # Wait for the pick until the earlier of Google's two limits. timeoutIn is "the length of
    # time after which the client should stop polling"; expireTime (about a week) is when the
    # picked items stop being readable. Using expireTime alone polled an abandoned pick every
    # few seconds for a week (row 50 follow-up, 2026-11-17).
    now = datetime.now(tz=UTC)
    limits = [
        t
        for t in (
            session.expire_time,
            None if session.timeout_s is None else now + timedelta(seconds=session.timeout_s),
        )
        if t is not None
    ]
    expires_at = min(limits) if limits else now + FALLBACK_SESSION_LIFETIME
    expire_in_s = None
    if session.expire_time is not None:
        expire_in_s = round((session.expire_time - now).total_seconds())
    structlog.get_logger().info(
        "photo_import_session_limits", timeout_s=session.timeout_s, expire_in_s=expire_in_s
    )

    await _make_room_for_a_pick(user, db)
    imp = PhotoImport(
        user_id=user.id,
        entry_id=entry_id,
        google_session_id=session.id,
        status="waiting",
        expires_at=expires_at,
    )
    db.add(imp)
    await db.commit()

    try:
        process_photo_import.apply_async(
            args=(str(imp.id),),
            kwargs={"poll_s": session.poll_interval_s},
            countdown=poll_countdown(session.poll_interval_s),
        )
    except Exception:
        # Without the worker the import could never finish: say so now.
        logger.exception("photo_import_queue_failed import_id=%s", imp.id)
        imp.status = "failed"
        await db.commit()
        try:
            await client.delete_session(session.id)
        except Exception as exc:  # noqa: BLE001 — the session expires at Google anyway
            logger.info("photo_import_session_delete_failed error=%s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="queue_unavailable") from None

    logger.info("photo_import_started import_id=%s", imp.id)
    return PhotoImportCreated(id=imp.id, picker_uri=session.picker_uri, status=imp.status)


async def _make_room_for_a_pick(user: User, db: AsyncSession) -> None:
    """End the caller's oldest waiting picks, so a new one makes at most MAX_WAITING.

    Never a refusal: the old ones are nearly always pickers closed without picking, and the
    parent has just asked for a new one. "expired" is what they would become anyway, and the
    page says to try again. The lock, held until the commit, makes picks started at once
    count each other.
    """
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('photo_imports:' || :uid))"),
        {"uid": str(user.id)},
    )
    waiting = (PhotoImport.user_id == user.id, PhotoImport.status == "waiting")
    oldest = (
        select(PhotoImport.id)
        .where(*waiting)
        .order_by(PhotoImport.created_at.desc(), PhotoImport.id.desc())
        .offset(MAX_WAITING - 1)
    )
    await db.execute(
        update(PhotoImport)
        .where(*waiting, PhotoImport.id.in_(oldest))
        .values(status="expired")
        .execution_options(synchronize_session=False)
    )


@router.get("/entries/{entry_id}/photo-imports", response_model=list[PhotoImportOut])
async def list_entry_photo_imports(
    entry_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[PhotoImportOut]:
    """The caller's own imports into this entry that they haven't dismissed, newest first."""
    from app.routers.v1.entries import _get_entry_or_404

    await _get_entry_or_404(entry_id, user, db)
    rows = (
        await db.execute(
            select(PhotoImport)
            .where(
                PhotoImport.entry_id == entry_id,
                PhotoImport.user_id == user.id,
                PhotoImport.dismissed_at.is_(None),
            )
            .order_by(PhotoImport.created_at.desc(), PhotoImport.id.desc())
        )
    ).scalars()
    return [_out(imp) for imp in rows]


@router.get("/photo-imports", response_model=list[PhotoImportOut])
async def list_library_photo_imports(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[PhotoImportOut]:
    """The caller's own library imports (no entry) that they haven't dismissed, newest first."""
    rows = (
        await db.execute(
            select(PhotoImport)
            .where(
                PhotoImport.entry_id.is_(None),
                PhotoImport.user_id == user.id,
                PhotoImport.dismissed_at.is_(None),
            )
            .order_by(PhotoImport.created_at.desc(), PhotoImport.id.desc())
        )
    ).scalars()
    return [_out(imp) for imp in rows]


@router.get("/photo-imports/{import_id}", response_model=PhotoImportOut)
async def get_photo_import(
    import_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PhotoImportOut:
    return _out(await _own_import(import_id, user, db))


@router.post("/photo-imports/{import_id}/cancel", response_model=PhotoImportOut)
async def cancel_photo_import(
    import_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PhotoImportOut:
    """Stop waiting for (or copying) a pick. Photos already added stay; a finished import is unchanged.

    The worker deletes the Google session on its next run.
    """
    imp = await _own_import(import_id, user, db)
    # Guarded: a worker (or the sweep) that just ended the import keeps its status.
    await db.execute(
        update(PhotoImport)
        .where(PhotoImport.id == imp.id, PhotoImport.status.in_(("waiting", "copying")))
        .values(status="cancelled")
    )
    await db.commit()
    await db.refresh(imp)
    return _out(imp)


@router.post("/photo-imports/{import_id}/dismiss", status_code=http_status.HTTP_204_NO_CONTENT)
async def dismiss_photo_import(
    import_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    """Hide the import's outcome from the entry or the Photos page."""
    imp = await _own_import(import_id, user, db)
    if imp.dismissed_at is None:
        imp.dismissed_at = datetime.now(tz=UTC)
        await db.commit()
