"""The Photos page (row 156): several photos at once, and the deleted ones.

Included before `photos.py`, whose `/photos/{photo_id}` would take these paths for a photo.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models import Photo, User
from app.routers.v1.photos import PhotoOut, _photo_out, photo_response
from app.services import photo_library as library
from app.services.erasing import erases_at, erasing_since

router = APIRouter(tags=["photo-library"])


class PhotosIn(BaseModel):
    photo_ids: list[uuid.UUID] = Field(min_length=1, max_length=library.MAX_AT_ONCE)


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


@router.get("/photos/deleted", response_model=list[DeletedPhotoOut])
async def list_deleted(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[DeletedPhotoOut]:
    since = await erasing_since(db)
    return [
        DeletedPhotoOut(**_photo_out(p).model_dump(), erases_at=erases_at(p.deleted_at, since))
        for p in await library.deleted_photos(db, user.id)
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
