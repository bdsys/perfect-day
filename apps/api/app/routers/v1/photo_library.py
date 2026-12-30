"""The Photos page (row 156): several photos at once, and the deleted ones.

Included before `photos.py`, whose `/photos/{photo_id}` would take these paths for a photo.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from datetime import time as clock_time
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.core.text import InputModel
from app.middleware.rate_limit import PHOTO_DOWNLOAD_LIMIT, limiter
from app.models import Photo, User
from app.routers.v1.photos import PhotoOut, _photo_out, photo_response
from app.services import download_ticket as tickets
from app.services import photo_library as library
from app.services import photo_shares as shares
from app.services import zip_stream
from app.services.erasing import erases_at, erasing_since
from app.services.find_entries import SEARCH_MAX_CHARS, entries_near, search_words
from app.services.photo_download import PhotosWanted, files_of
from app.services.photo_ingest import photo_zone, zone_named
from app.services.photo_limits import attached_counts
from app.services.read_only import read_only_ids_for_owners
from app.services.sharing import managed_diaries
from app.services.tier import limits_for

router = APIRouter(tags=["photo-library"])


class PhotosIn(BaseModel):
    photo_ids: list[uuid.UUID] = Field(min_length=1, max_length=library.MAX_AT_ONCE)


class DateIn(PhotosIn, InputModel):
    day: date
    time: clock_time | None = None  # each keeps its own
    time_zone: str | None = Field(default=None, max_length=64)  # the browser's


class DownloadIn(PhotosIn, InputModel):
    time_zone: str | None = Field(default=None, max_length=64)  # the browser's, for the names


class TicketOut(BaseModel):
    ticket: str  # sent back in a form, never in an address


class SendIn(BaseModel):
    photo_ids: list[uuid.UUID] = Field(min_length=1, max_length=shares.MAX_PHOTOS)
    friend_id: uuid.UUID


class SentOut(BaseModel):
    sent: int
    already: int  # in their box before this


class NearIn(InputModel):
    near: date | None = None  # the day most of the photos are of
    # In the body, never the address, which is logged: what somebody looks for is private.
    words: Annotated[str, StringConstraints(max_length=SEARCH_MAX_CHARS)] = ""


class PhotoEntryOut(BaseModel):
    id: uuid.UUID
    title: str | None
    entry_date: date
    entry_end_date: date | None
    diary_name: str | None  # None: they are only tagged in it


class EntryPlaceOut(BaseModel):
    id: uuid.UUID
    title: str | None
    entry_date: date
    entry_end_date: date | None
    diary_id: uuid.UUID
    diary_name: str
    room: int | None  # how many more photos it takes; None: no limit


class DiaryPlaceOut(BaseModel):
    id: uuid.UUID
    name: str


class PlacesOut(BaseModel):
    entries: list[EntryPlaceOut]
    diaries: list[DiaryPlaceOut]  # where a new entry can be made


class DeletedPhotoOut(PhotoOut):
    erases_at: datetime


@router.post("/photos/delete", status_code=status.HTTP_204_NO_CONTENT)
async def delete_several(
    body: PhotosIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    from app.workers.tasks import queue_location_refresh

    entry_ids = await library.delete_photos(db, user, body.photo_ids)
    await db.commit()  # so the worker sees the photos gone
    for entry_id in entry_ids:
        queue_location_refresh(entry_id)


@router.post("/photos/date", status_code=status.HTTP_204_NO_CONTENT)
async def change_dates(
    body: DateIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    # The page shows each photo on the day it was where the browser is.
    zone = zone_named(body.time_zone) or await photo_zone(db, user.id) or UTC
    await library.change_date(db, user, body.photo_ids, body.day, body.time, zone)
    await db.commit()


@router.post("/photos/own-date", status_code=status.HTTP_204_NO_CONTENT)
async def own_dates(
    body: PhotosIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    await library.own_date(db, user, body.photo_ids)
    await db.commit()


_DOWNLOAD_RUNNING = HTTPException(
    status_code=409,
    detail={"code": "download_running", "message": "Another download is running."},
)
_DOWNLOAD_EXPIRED = HTTPException(
    status_code=410,
    detail={"code": "download_expired", "message": "Ask for the download again."},
)


@router.post("/photos/download", response_model=TicketOut)
@limiter.limit(PHOTO_DOWNLOAD_LIMIT)
async def ask_for_download(
    request: Request,
    body: DownloadIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> TicketOut:
    await library.hold_live(db, user, body.photo_ids)
    if await zip_stream.is_running(user.id):
        raise _DOWNLOAD_RUNNING
    zone = zone_named(body.time_zone) or await photo_zone(db, user.id)
    name = zone.key if zone else "UTC"
    wanted = PhotosWanted(photo_ids=body.photo_ids, zone=name)
    return TicketOut(ticket=await tickets.make(user, wanted))


@router.post("/photos/download/file", response_model=None)
async def download_file(
    ticket: str = Form("", max_length=100),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    """The zip file, for whoever has the ticket. A hidden frame on the Photos page asks for it,
    and only notices whether the answer is a file."""
    found = await tickets.use(db, ticket, PhotosWanted)
    if found is None:
        raise _DOWNLOAD_EXPIRED
    user, wanted = found
    zone = zone_named(wanted.zone) or UTC
    files = await files_of(db, user.id, wanted.photo_ids, zone)
    if not files:
        raise _DOWNLOAD_EXPIRED
    turn = await zip_stream.take_turn(user.id)
    if turn is None:
        raise _DOWNLOAD_RUNNING
    name = f"Perfect Day photos {datetime.now(tz=zone):%Y-%m-%d}.zip"
    return StreamingResponse(
        zip_stream.zip_parts(turn, files),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/photos/{photo_id}/entries", response_model=list[PhotoEntryOut])
async def entries_of_photo(
    photo_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[PhotoEntryOut]:
    """Never a word about an entry they can't open."""
    return [
        PhotoEntryOut(
            id=entry.id,
            title=entry.title,
            entry_date=entry.entry_date,
            entry_end_date=entry.entry_end_date,
            diary_name=diary_name,
        )
        for entry, diary_name in await library.entries_of(db, user.id, photo_id)
    ]


@router.get("/photos/deleted", response_model=list[DeletedPhotoOut])
async def list_deleted(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[DeletedPhotoOut]:
    since = await erasing_since(db)
    return [
        DeletedPhotoOut(**_photo_out(p).model_dump(), erases_at=erases_at(p.deleted_at, since))
        for p in await library.deleted_photos(db, user.id)
        if p.deleted_at is not None
    ]


@router.get("/photos/deleted/{photo_id}/thumb")
async def deleted_picture(
    photo_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    """The small picture, for the person whose photo it is and nobody else."""
    photo = await db.scalar(
        select(Photo).where(
            Photo.id == photo_id, library.in_library(user.id), Photo.deleted_at.is_not(None)
        )
    )
    if photo is None:
        raise HTTPException(status_code=404, detail="not_found")
    return await photo_response(photo, "thumb", user)


@router.post("/photos/restore", response_model=library.RestoredOut)
async def restore_several(
    body: PhotosIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> library.RestoredOut:
    from app.workers.tasks import queue_location_refresh

    try:
        done = await library.restore_photos(db, user, body.photo_ids)
        await db.commit()
    except IntegrityError:
        # The same photo was being uploaded again at this very moment. Trying again finds it.
        await db.rollback()
        raise HTTPException(status_code=409, detail="try_again") from None
    for entry_id in done.entry_ids:
        queue_location_refresh(entry_id)
    return done.out


ENTRIES_SHOWN = 20


@router.post("/photo-entries", response_model=PlacesOut)
async def entries_to_add_to(
    body: NearIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PlacesOut:
    """Entries, and diaries for a new one, that take photos from this person now."""
    managed = await managed_diaries(db, user.id)
    closed = await read_only_ids_for_owners(db, {d.owner_user_id: tier for d, tier in managed})
    diaries = {d.id: (d, tier) for d, tier in managed if d.id not in closed}
    entries = await entries_near(
        db, list(diaries), body.near, search_words(body.words), ENTRIES_SHOWN
    )
    on = await attached_counts(db, [e.id for e in entries])
    out = []
    for e in entries:
        diary, tier = diaries[e.diary_id]
        limit = limits_for(tier).photos_per_entry
        out.append(
            EntryPlaceOut(
                id=e.id,
                title=e.title,
                entry_date=e.entry_date,
                entry_end_date=e.entry_end_date,
                diary_id=diary.id,
                diary_name=diary.name,
                room=None if limit is None else max(0, limit - on.get(e.id, 0)),
            )
        )
    named = sorted((d for d, _ in diaries.values()), key=lambda d: (d.created_at, d.id))
    return PlacesOut(entries=out, diaries=[DiaryPlaceOut(id=d.id, name=d.name) for d in named])


@router.post("/photos/send", response_model=SentOut)
async def send_to_friend(
    body: SendIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> SentOut:
    if len(set(body.photo_ids)) != len(body.photo_ids):
        raise HTTPException(status_code=422, detail="duplicate_photo")
    await library.hold_live(db, user, body.photo_ids)
    received = await shares.send_from_library(
        db, body.photo_ids, user, body.friend_id, datetime.now(tz=UTC)
    )
    await db.commit()
    for received_id in received:
        shares.queue_shared_photo(received_id)
    return SentOut(sent=len(received), already=len(body.photo_ids) - len(received))
