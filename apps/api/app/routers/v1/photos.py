"""Photo upload, encryption, retrieval, and attachment endpoints."""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import date, datetime
from typing import Literal

import structlog
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi import status as http_status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import Select, Uuid, and_, bindparam, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import ClientDisconnect

from app.core.auth import get_current_user
from app.core.database import get_db
from app.core.photo_crypto import (
    PURPOSE_DISPLAY,
    PURPOSE_FULL,
    PURPOSE_THUMB,
    iter_decrypt_stream,
    photo_fingerprint,
    unwrap_dek,
)
from app.middleware.rate_limit import PHOTO_COPY_LIMIT, PHOTO_UPLOAD_LIMIT, limiter
from app.models import Diary, DiaryPermission, Entry, EntryPhoto, Photo, ReceivedPhoto, User
from app.services.entry_access import seen_by_member, tagged_in
from app.services.photo_ingest import (
    PhotoAlreadyStored,
    UnsupportedPhoto,
    ingest_photo,
    photo_zone,
)
from app.services.photo_library import delete_photos, on_any_entry, on_entries
from app.services.photo_limits import ensure_photo_room
from app.services.photos import (
    MAX_BYTES,
    make_save_copy,
    make_screen_jpeg,
    stream_object,
    strip_location,
    what_makes_a_photo,
)
from app.services.read_only import ensure_diary_writable
from app.services.storage import (
    StorageOut,
    StorageRoomOut,
    counts_toward,
    ensure_storage_room,
    storage_out,
)

logger = logging.getLogger(__name__)
log = structlog.get_logger()
router = APIRouter(tags=["photos"])

# Not a registered status: what nginx logs when the client closed the connection first.
CLIENT_CLOSED_REQUEST = 499


class PhotoOut(BaseModel):
    id: uuid.UUID
    mime_type: str | None
    bytes: int | None
    taken_at: datetime | None
    lat: float | None
    lon: float | None
    source: str
    finalized_at: datetime | None
    created_at: datetime
    deleted_at: datetime | None
    has_thumbnail: bool

    model_config = ConfigDict(from_attributes=True)


class LibraryPhotoOut(PhotoOut):
    # Of the entries this person can open: how many it is on, and whether one of them is
    # "Just for us".
    entries: int = 0
    just_us: bool = False
    loose: bool = True  # on no entry at all, also none that they can't open
    date_changed: bool = False  # by them; then own_taken_at is what the photo itself says
    own_taken_at: datetime | None = None


class UploadedPhotoOut(PhotoOut):
    # The uploader had this very photo, so nothing new was stored.
    already_in_library: bool = False


class AttachedPhotoOut(PhotoOut):
    # It was on the entry before this request.
    already_on_entry: bool = False


class PhotoAttachRequest(BaseModel):
    photo_id: uuid.UUID
    position: int | None = None


def _photo_out(photo) -> PhotoOut:
    return PhotoOut(
        id=photo.id,
        mime_type=photo.mime_type,
        bytes=photo.bytes,
        taken_at=photo.taken_at,
        lat=float(photo.lat) if photo.lat is not None else None,
        lon=float(photo.lon) if photo.lon is not None else None,
        source=photo.source,
        finalized_at=photo.finalized_at,
        created_at=photo.created_at,
        deleted_at=photo.deleted_at,
        has_thumbnail=photo.thumbnail_s3_key is not None,
    )


def _uploaded(photo: Photo, *, already_in_library: bool = False) -> UploadedPhotoOut:
    return UploadedPhotoOut(
        **_photo_out(photo).model_dump(), already_in_library=already_in_library
    )


async def _owner_of(db: AsyncSession, diary: Diary) -> User:
    owner = await db.get(User, diary.owner_user_id)
    assert owner is not None
    return owner


async def read_capped_bytearray(request: Request) -> bytearray:
    """The raw request body, read in memory only until it passes MAX_BYTES (then 413).

    Returned as the buffer it was read into, with no final copy: guest uploads pass it
    straight to encryption, so each upload holds one copy of its body, not two.
    """
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="size_exceeds_limit")
    data = bytearray()
    try:
        async for chunk in request.stream():
            data += chunk
            if len(data) > MAX_BYTES:
                raise HTTPException(status_code=413, detail="size_exceeds_limit")
    except ClientDisconnect:
        # The browser went away (locked phone, closed tab, dead spot): ordinary, so not an
        # error. Nothing is stored yet, and nobody is left to read the answer.
        log.info("upload_cancelled", received_bytes=len(data))
        raise HTTPException(CLIENT_CLOSED_REQUEST, detail="upload_cancelled") from None
    return data


async def read_capped_body(request: Request) -> bytes:
    """The raw request body as bytes, read in memory only until it passes MAX_BYTES."""
    return bytes(await read_capped_bytearray(request))


async def _photo_of_upload(
    db: AsyncSession, user_id: uuid.UUID, upload_id: uuid.UUID
) -> Photo | None:
    """The live photo an earlier copy of this upload stored, if any."""
    return (
        await db.execute(
            select(Photo).where(
                Photo.user_id == user_id,
                Photo.source == "upload",
                Photo.external_id == str(upload_id),
                Photo.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()


def _fingerprint(user_id: uuid.UUID, data: bytes) -> bytes:
    return photo_fingerprint(user_id, what_makes_a_photo(data))


async def _photo_you_have(
    db: AsyncSession, user_id: uuid.UUID, fingerprint: bytes
) -> Photo | None:
    """The live photo *user_id* made of this very photo by uploading it before, if any."""
    return (
        await db.execute(
            select(Photo).where(
                Photo.user_id == user_id,
                Photo.fingerprint == fingerprint,
                Photo.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()


async def _stored_before(
    db: AsyncSession, user_id: uuid.UUID, upload_id: uuid.UUID | None, fingerprint: bytes
) -> UploadedPhotoOut | None:
    """The answer to an upload that needs nothing stored: an earlier copy of the same request,
    or a photo this person already has. Only the second is "already in your library"."""
    if upload_id is not None:
        earlier = await _photo_of_upload(db, user_id, upload_id)
        if earlier is not None:
            return _uploaded(earlier)
    same = await _photo_you_have(db, user_id, fingerprint)
    return _uploaded(same, already_in_library=True) if same is not None else None


@router.post("/photos", response_model=UploadedPhotoOut, status_code=201)
@limiter.limit(PHOTO_UPLOAD_LIMIT)
async def upload_photo(
    request: Request,
    entry_id: uuid.UUID | None = None,
    x_upload_id: uuid.UUID | None = Header(default=None),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> UploadedPhotoOut:
    """Store the image sent as the raw request body, encrypted.

    The handler takes no body parameter on purpose: a multipart/form parameter
    makes the framework read the whole body (spooling it to disk in plaintext)
    before auth or the size cap could run. Here auth runs first, and the body is
    read in memory only until it passes MAX_BYTES.

    *entry_id* is the entry the photo is about to be attached to: it then needs room in the
    diary owner's storage, not the uploader's. The photo itself goes into the uploader's
    library either way. A photo that doesn't name its time zone was taken in that diary's,
    or with no entry in the uploader's (photo_ingest.photo_zone).

    X-Upload-Id is a random id the app makes per picked photo and repeats when it sends
    that photo again, because it can lose the answer to a request that worked. The photo
    keeps it as `external_id`, whose unique index makes the repeat answer with the first
    photo instead of storing a second. The body is read either way: answering before a
    browser has finished sending looks like a dropped connection to it. After an interrupted
    try the app first sends the id with an empty body: the photo if it is stored, else the
    415 any empty body gets.

    A photo this person uploaded before (photos.what_makes_a_photo) is not stored again. The
    answer is the photo they have, with `already_in_library`. It needs no room, so it comes
    before the check.
    """
    user_id = user.id  # readable after a rollback, when `user` no longer is
    payer = user
    diary_timezone = None
    if entry_id is not None:
        from app.routers.v1.entries import _get_entry_or_404

        _, diary, _ = await _get_entry_or_404(entry_id, user, db, require_editor=True)
        await ensure_diary_writable(db, diary)
        payer = await _owner_of(db, diary)
        diary_timezone = diary.timezone
    data = await read_capped_body(request)
    fingerprint = await run_in_threadpool(_fingerprint, user_id, data)
    before = await _stored_before(db, user_id, x_upload_id, fingerprint)
    if before is not None:
        return before
    zone = await photo_zone(db, user_id, diary_timezone)
    try:
        photo = await ingest_photo(
            db,
            owner=user,
            data=data,
            source="upload",
            storage_of=payer,
            external_id=str(x_upload_id) if x_upload_id is not None else None,
            zone=zone,
            fingerprint=fingerprint,
        )
    except UnsupportedPhoto:
        raise HTTPException(status_code=415, detail="unsupported_mime") from None
    except (PhotoAlreadyStored, HTTPException):
        # Another copy was still being stored when this one looked, and has finished since. It
        # may have taken the last of the room too, so a refusal (the 403) looks again as well.
        await db.rollback()
        before = await _stored_before(db, user_id, x_upload_id, fingerprint)
        if before is None:
            raise
        return before
    return _uploaded(photo)


# ---------------------------------------------------------------------------
# Task 18: GET /v1/photos — user-global photo library
# ---------------------------------------------------------------------------


@router.get("/photos", response_model=list[LibraryPhotoOut])
async def list_user_photos(
    near: date | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[LibraryPhotoOut]:
    q = (
        select(Photo)
        .where(
            Photo.user_id == user.id,
            Photo.deleted_at.is_(None),
            Photo.finalized_at.is_not(None),
            # Photos in the Shared-with-you box live there, not in the library (row 72).
            ~exists().where(ReceivedPhoto.photo_id == Photo.id),
        )
    )
    if near is None:
        q = q.order_by(Photo.created_at.desc())
    else:
        # Closest to the entry's date first; photos with no date after those. The day is the
        # one it was where the person is, not in UTC.
        zone = await photo_zone(db, user.id)
        local = func.timezone(zone.key if zone is not None else "UTC", Photo.taken_at)
        gap = func.abs(func.date(local) - near)
        q = q.order_by(Photo.taken_at.is_(None), gap.asc(), Photo.created_at.desc())
    rows = (await db.execute(q)).scalars().all()
    on = await on_entries(db, user.id)
    used = await on_any_entry(db, user.id)
    out = []
    for p in rows:
        entries, just_us = on.get(p.id, (0, False))
        out.append(
            LibraryPhotoOut(
                **_photo_out(p).model_dump(),
                entries=entries,
                just_us=just_us,
                loose=p.id not in used,
                date_changed=p.date_changed,
                own_taken_at=p.own_taken_at,
            )
        )
    return out


# ---------------------------------------------------------------------------
# Task 12: GET /v1/photos/{id}?kind=full|thumb|original
# ---------------------------------------------------------------------------


def _readable_photo_query() -> Select[tuple[Photo]]:
    """The photo :photo_id if :user_id may read it (design/03 "Photo authorization").

    Readable when the user uploaded it, or when it is attached to a live entry
    in a live diary the user is in and the entry is one they can see, or to one
    they are tagged in (services/entry_access.py).
    """
    photo_id = bindparam("photo_id", type_=Uuid)
    user_id = bindparam("user_id", type_=Uuid)
    shared = exists(
        select(EntryPhoto.photo_id)
        .join(Entry, Entry.id == EntryPhoto.entry_id)
        .join(Diary, Diary.id == Entry.diary_id)
        .outerjoin(
            DiaryPermission,
            and_(DiaryPermission.diary_id == Diary.id, DiaryPermission.user_id == user_id),
        )
        .where(
            EntryPhoto.photo_id == Photo.id,
            Entry.deleted_at.is_(None),
            Diary.deleted_at.is_(None),
            or_(
                and_(
                    or_(Diary.owner_user_id == user_id, DiaryPermission.user_id.is_not(None)),
                    seen_by_member(user_id),
                ),
                tagged_in(user_id),
            ),
        )
    )
    return select(Photo).where(
        Photo.id == photo_id,
        Photo.deleted_at.is_(None),
        Photo.finalized_at.is_not(None),
        or_(Photo.user_id == user_id, shared),
    )


# Built once: building it was the largest single cost of serving a thumbnail, and a page
# asks for dozens. It still runs, with the caller's id, for every picture.
_READABLE_PHOTO = _readable_photo_query()


async def _readable_photo(photo_id: uuid.UUID, user: User, db: AsyncSession) -> Photo | None:
    """The photo if *user* may read it, else None."""
    result = await db.execute(_READABLE_PHOTO, {"photo_id": photo_id, "user_id": user.id})
    return result.scalar_one_or_none()


# No browser and nothing between us may keep a copy: every view asks here, so access is
# checked every time and a child's photo is on no disk but ours (like guest photos).
_NOT_KEPT = {"Cache-Control": "private, no-store"}


def _read_object(key: str, dek: bytes, purpose: bytes) -> bytes:
    """One stored photo object, decrypted whole. Blocking: run it in an executor."""
    s3_body = stream_object(key)

    def exact_read(n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = s3_body.read(n - len(buf))
            if not chunk:
                break
            buf += chunk
        return buf

    return b"".join(iter_decrypt_stream(exact_read, dek, purpose))


PhotoKind = Literal["full", "thumb", "original", "screen"]


@router.get("/photos/{photo_id}")
async def get_photo(
    photo_id: uuid.UUID,
    kind: PhotoKind = "full",
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
):
    photo = await _readable_photo(photo_id, user, db)
    if photo is None:
        raise HTTPException(status_code=404, detail="not_found")
    return await photo_response(photo, kind, user)


async def photo_response(photo: Photo, kind: PhotoKind, user: User) -> Response:
    """The picture itself. The caller has checked that *user* may see it."""
    # Determine which S3 key to use; fall back to full when thumb is absent
    if kind == "thumb" and photo.thumbnail_s3_key is not None:
        key = photo.thumbnail_s3_key
        media_type = "image/jpeg"
        purpose = PURPOSE_THUMB
    elif kind in ("full", "screen") and photo.display_s3_key is not None:
        # JPEG copy of a HEIC photo; made without EXIF, so no location to strip.
        key = photo.display_s3_key
        media_type = "image/jpeg"
        purpose = PURPOSE_DISPLAY
    else:
        key = photo.s3_key
        media_type = photo.mime_type or "application/octet-stream"
        purpose = PURPOSE_FULL

    if photo.dek_ciphertext is None:
        raise HTTPException(status_code=409, detail="not_finalized")
    dek = unwrap_dek(photo.dek_ciphertext, photo.user_id)

    if purpose == PURPOSE_THUMB:
        # Small enough to read whole: one trip to a worker thread, not one per piece.
        data = await run_in_threadpool(_read_object, key, dek, purpose)
        return Response(data, media_type=media_type, headers=_NOT_KEPT)

    if kind == "screen":
        # Re-made small and without metadata, for the uploader too (row 121).
        loop = asyncio.get_event_loop()
        data = await loop.run_in_executor(None, _read_object, key, dek, purpose)
        try:
            data = await loop.run_in_executor(None, make_screen_jpeg, data)
        except ValueError:
            logger.warning("photo %s could not be made screen size", photo.id)
            raise HTTPException(status_code=409, detail="unreadable_photo") from None
        return Response(data, media_type="image/jpeg", headers=_NOT_KEPT)

    if purpose == PURPOSE_FULL and (kind != "original" or photo.user_id != user.id):
        # Family sees the picture, not where it was taken (S-12). Nor does the uploader's own
        # page hold that: pressing and holding the picture saves what is on it (Andrew,
        # 2026-12-24). `original` gives the uploader the file as stored.
        loop = asyncio.get_event_loop()
        data = await loop.run_in_executor(None, _read_object, key, dek, purpose)
        try:
            data = await loop.run_in_executor(
                None, lambda: strip_location(data, photo.mime_type or "")
            )
        except ValueError:
            logger.warning("photo %s could not be re-saved without location", photo.id)
            raise HTTPException(status_code=409, detail="unreadable_photo")
        return Response(data, media_type=media_type, headers=_NOT_KEPT)

    def _stream():
        s3_body = stream_object(key)

        def exact_read(n: int) -> bytes:
            buf = b""
            while len(buf) < n:
                chunk = s3_body.read(n - len(buf))
                if not chunk:
                    break
                buf += chunk
            return buf

        yield from iter_decrypt_stream(exact_read, dek, purpose)

    return StreamingResponse(_stream(), media_type=media_type, headers=_NOT_KEPT)


# ---------------------------------------------------------------------------
# Task 13: DELETE /v1/photos/{id}
# ---------------------------------------------------------------------------


@router.delete("/photos/{photo_id}", status_code=http_status.HTTP_204_NO_CONTENT)
async def delete_photo(
    photo_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    result = await db.execute(
        select(Photo).where(
            Photo.id == photo_id,
            Photo.user_id == user.id,
            Photo.deleted_at.is_(None),
        )
    )
    photo = result.scalar_one_or_none()
    if photo is None:
        raise HTTPException(status_code=404, detail="not_found")
    box_row = (
        await db.execute(select(ReceivedPhoto).where(ReceivedPhoto.photo_id == photo_id))
    ).scalar_one_or_none()
    if box_row is not None:
        # A copy in the "sent to you" box: delete it the way the box does (objects and
        # rows), or the box keeps a `ready` item whose picture is gone.
        from app.services.photo_shares import delete_received

        await delete_received(db, box_row.id, user)
        await db.commit()
        return
    entry_ids = await delete_photos(db, user, [photo_id])
    await db.commit()  # so the worker sees the photo gone
    from app.workers.tasks import queue_location_refresh

    for entry_id in entry_ids:
        queue_location_refresh(entry_id)


# ---------------------------------------------------------------------------
# Task 15: Entry photo attach/detach
# ---------------------------------------------------------------------------


@router.post("/entries/{entry_id}/photos", status_code=http_status.HTTP_201_CREATED)
async def attach_photo_to_entry(
    entry_id: uuid.UUID,
    body: PhotoAttachRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> AttachedPhotoOut:
    from app.routers.v1.entries import _get_entry_or_404, lock_live_entry

    # require_editor=True rejects viewers with 403
    entry, diary, role = await _get_entry_or_404(entry_id, user, db, require_editor=True)
    await ensure_diary_writable(db, diary)

    # Verify photo ownership and finalized
    result = await db.execute(
        select(Photo).where(
            Photo.id == body.photo_id,
            Photo.user_id == user.id,
            Photo.deleted_at.is_(None),
            Photo.finalized_at.is_not(None),
            # A Shared-with-you photo goes into a diary only through its own "add" (row 72),
            # which makes the diary owner's copy and empties the box.
            ~exists().where(ReceivedPhoto.photo_id == Photo.id),
        )
        # FOR KEY SHARE, what the new link's foreign key takes anyway, but asked for here:
        # a photo being erased at this moment is "not found", not a failed insert.
        .with_for_update(read=True, key_share=True)
    )
    photo = result.scalar_one_or_none()
    if photo is None:
        raise HTTPException(status_code=404, detail="photo_not_found")

    # Idempotent attach — if already linked, optionally update position; else insert
    link = select(EntryPhoto).where(
        EntryPhoto.entry_id == entry_id,
        EntryPhoto.photo_id == body.photo_id,
    )
    existing = (await db.execute(link)).scalar_one_or_none()
    if existing is None:
        # Look again once the entry is held: the same attach, sent twice because its first
        # answer was lost, may have been finishing. Without this the repeat is refused for
        # the place its own photo took, or fails on the link's primary key.
        await lock_live_entry(db, entry_id)
        existing = (await db.execute(link)).scalar_one_or_none()
    if existing is None:
        # The plan is the diary owner's, whoever attaches.
        owner = await _owner_of(db, diary)
        # lock=False: the entry is already held, so two attaches can't both see the last place.
        await ensure_photo_room(db, entry_id, owner, lock=False)
        if not await counts_toward(db, photo.id, owner.id):
            await ensure_storage_room(db, owner, photo.bytes or 0)
        ep = EntryPhoto(
            entry_id=entry_id,
            photo_id=body.photo_id,
            position=body.position,
            added_by_user_id=user.id,
        )
        db.add(ep)
        await db.flush()
    elif body.position is not None:
        existing.position = body.position

    if existing is None:
        # A photo may carry GPS: the entry's place (and weather) may change.
        # Commit first so the worker sees the new link.
        await db.commit()
        from app.workers.tasks import queue_location_refresh

        queue_location_refresh(entry_id)
    return AttachedPhotoOut(
        **_photo_out(photo).model_dump(), already_on_entry=existing is not None
    )


@router.get("/entries/{entry_id}/photo-storage", response_model=StorageRoomOut)
async def entry_photo_storage(
    entry_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> StorageOut:
    """Whether the diary's owner has room for more photos. Never how much they use."""
    from app.routers.v1.entries import _get_entry_or_404

    _, diary, _ = await _get_entry_or_404(entry_id, user, db, require_editor=True)
    return await storage_out(db, await _owner_of(db, diary))


@router.delete(
    "/entries/{entry_id}/photos/{photo_id}",
    status_code=http_status.HTTP_204_NO_CONTENT,
)
async def detach_photo_from_entry(
    entry_id: uuid.UUID,
    photo_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    from app.routers.v1.entries import _get_entry_or_404

    entry, diary, role = await _get_entry_or_404(entry_id, user, db, require_editor=True)
    await ensure_diary_writable(db, diary)

    result = await db.execute(
        select(EntryPhoto).where(
            EntryPhoto.entry_id == entry_id,
            EntryPhoto.photo_id == photo_id,
        )
    )
    ep = result.scalar_one_or_none()
    if ep is not None:
        await db.delete(ep)
        await db.commit()  # so the worker sees the link gone
        from app.workers.tasks import queue_location_refresh

        queue_location_refresh(entry_id)


# ---------------------------------------------------------------------------
# Task 16: GET /v1/photos/{id}/metadata
# ---------------------------------------------------------------------------


@router.get("/photos/{photo_id}/metadata", response_model=PhotoOut)
async def get_photo_metadata(
    photo_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PhotoOut:
    result = await db.execute(
        select(Photo).where(
            Photo.id == photo_id,
            Photo.user_id == user.id,
            Photo.deleted_at.is_(None),
        )
    )
    photo = result.scalar_one_or_none()
    if photo is None:
        raise HTTPException(status_code=404, detail="not_found")
    return _photo_out(photo)


# ---------------------------------------------------------------------------
# GET /v1/photos/{id}/copy: the Save button in the full-screen view
# ---------------------------------------------------------------------------


@router.get("/photos/{photo_id}/copy")
@limiter.shared_limit(PHOTO_COPY_LIMIT, scope="photo-copy")
async def get_photo_copy(
    request: Request,
    photo_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    """A full-size copy to keep, for anyone who may see the photo.

    Clean for everyone, the uploader too: a saved picture is the one that gets sent on, so
    it never says where, when or with what it was taken. `?kind=original` gives the uploader
    the file as stored, which is why saving has its own address.
    """
    photo = await _readable_photo(photo_id, user, db)
    if photo is None:
        raise HTTPException(status_code=404, detail="not_found")
    if photo.dek_ciphertext is None:
        raise HTTPException(status_code=409, detail="not_finalized")
    dek = unwrap_dek(photo.dek_ciphertext, photo.user_id)
    # From the original, a HEIC too: the stored JPEG of it is smaller.
    key, mime = photo.s3_key, photo.mime_type or "image/jpeg"

    def make() -> tuple[bytes, str]:
        return make_save_copy(_read_object(key, dek, PURPOSE_FULL), mime)

    try:
        data, media_type = await asyncio.get_running_loop().run_in_executor(None, make)
    except ValueError:
        logger.warning("photo %s could not be made ready to save", photo.id)
        raise HTTPException(status_code=409, detail="unreadable_photo") from None
    return Response(data, media_type=media_type, headers={"Cache-Control": "private, no-store"})
