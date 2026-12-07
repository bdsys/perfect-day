"""Guest photos, the parent's side: the queue of waiting photos, adding one to an entry,
deleting. Owners and editors only; the guests' own routes are in `public.py`."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models import Diary, GuestPhoto, User
from app.routers.v1.diaries import _get_diary_or_404
from app.services.guest_photos import (
    GuestPhotoQueueOut,
    ImageKind,
    add_to_entry,
    delete_photo,
    load_guest_image,
    review_queue,
)
from app.services.read_only import ensure_diary_writable

router = APIRouter(tags=["guest-photos"])


def _now() -> datetime:
    """The clock for this router; tests replace it."""
    return datetime.now(tz=UTC)


class AddIn(BaseModel):
    entry_id: uuid.UUID | None = None
    entry_date: date | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> AddIn:
        if (self.entry_id is None) == (self.entry_date is None):
            raise ValueError("send exactly one of entry_id or entry_date")
        return self


class AddedOut(BaseModel):
    entry_id: uuid.UUID
    photo_id: uuid.UUID


async def _managed_diary(db: AsyncSession, diary_id: uuid.UUID, user: User) -> Diary:
    diary, role = await _get_diary_or_404(diary_id, user, db)
    if role == "viewer":
        raise HTTPException(status_code=403, detail="forbidden")
    return diary


async def _photo_and_diary(
    db: AsyncSession, photo_id: uuid.UUID, user: User
) -> tuple[GuestPhoto, Diary]:
    gp = (
        await db.execute(select(GuestPhoto).where(GuestPhoto.id == photo_id))
    ).scalar_one_or_none()
    if gp is None:
        raise HTTPException(status_code=404, detail="not_found")
    return gp, await _managed_diary(db, gp.diary_id, user)


@router.get("/diaries/{diary_id}/guest-photos", response_model=GuestPhotoQueueOut)
async def list_guest_photos(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> GuestPhotoQueueOut:
    diary = await _managed_diary(db, diary_id, user)
    return await review_queue(db, diary)


@router.get("/guest-photos/{photo_id}/image")
async def guest_photo_image(
    photo_id: uuid.UUID,
    kind: Literal["thumb", "full"] = Query("thumb"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    gp, _ = await _photo_and_diary(db, photo_id, user)
    image_kind: ImageKind = kind
    try:
        data = await asyncio.get_running_loop().run_in_executor(
            None, load_guest_image, gp, image_kind
        )
    except LookupError:
        raise HTTPException(status_code=404, detail="not_found") from None
    return Response(
        content=data, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"}
    )


@router.post(
    "/guest-photos/{photo_id}/add", response_model=AddedOut, status_code=status.HTTP_201_CREATED
)
async def add_guest_photo(
    photo_id: uuid.UUID,
    body: AddIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> AddedOut:
    gp, diary = await _photo_and_diary(db, photo_id, user)
    await ensure_diary_writable(db, diary)
    new_entry = body.entry_date is not None
    entry, photo = await add_to_entry(
        db, gp, diary, entry_id=body.entry_id, entry_date=body.entry_date, added_by=user.id
    )
    if new_entry:
        # Work out its place (home place, for now) so it gets weather. The commit above
        # means the worker sees the entry.
        from app.workers.tasks import queue_location_refresh

        queue_location_refresh(entry.id)
    return AddedOut(entry_id=entry.id, photo_id=photo.id)


@router.delete("/guest-photos/{photo_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_guest_photo(
    photo_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    gp, _ = await _photo_and_diary(db, photo_id, user)
    locked = (
        await db.execute(
            select(GuestPhoto)
            .where(GuestPhoto.id == gp.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if locked is None:
        raise HTTPException(status_code=404, detail="not_found")
    if locked.status == "added":
        raise HTTPException(status_code=409, detail="photo_kept")
    await delete_photo(db, locked)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
