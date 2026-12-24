"""The photo inbox (row 126): one list of the photos waiting for the caller to file.

Pictures, adding and deleting are in `guest_photos.py` and `photo_shares.py`."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models import User
from app.routers.v1.diaries import _get_diary_or_404
from app.services import photo_inbox as inbox
from app.services.photo_inbox import PhotoInboxOut

router = APIRouter(tags=["photo-inbox"])


@router.get("/photo-inbox", response_model=PhotoInboxOut)
async def get_photo_inbox(
    diary_id: uuid.UUID | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PhotoInboxOut:
    """Guests' photos for the diaries the caller owns or edits, and photos other parents
    sent the caller, newest first. With `diary_id`, that diary's guest photos only: 404 to
    a stranger and 403 to a viewer, as for the diary's own pages."""
    if diary_id is not None:
        _, role = await _get_diary_or_404(diary_id, user, db)
        if role == "viewer":
            raise HTTPException(status_code=403, detail="forbidden")
    return await inbox.photo_inbox(db, user, only=diary_id)
