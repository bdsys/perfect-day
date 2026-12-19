"""What people in a diary may see of each other (row 121)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models import Diary, DiaryPermission, User
from app.routers.v1.profile import _image, _jpeg

router = APIRouter(prefix="/people", tags=["people"])


@router.get("/{user_id}/avatar")
async def get_person_avatar(
    user_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    """The picture of someone whose live diary the caller is in, or the caller's own.

    Everyone else gets the same 404 as for a person with no picture, so it says nothing
    about who exists. A missing file changes nothing here: only its owner's own look
    starts the 7 days in which a lost picture is forgotten (row 94).
    """
    owns_a_diary_i_am_in = exists().where(
        Diary.owner_user_id == User.id,
        Diary.deleted_at.is_(None),
        DiaryPermission.diary_id == Diary.id,
        DiaryPermission.user_id == user.id,
    )
    person = await db.scalar(
        select(User).where(User.id == user_id, or_(User.id == user.id, owns_a_diary_i_am_in))
    )
    if person is None or person.avatar_s3_key is None or person.avatar_dek_ciphertext is None:
        raise HTTPException(status_code=404, detail="not_found")
    jpeg = await _jpeg(person, person.avatar_s3_key, person.avatar_dek_ciphertext)
    if jpeg is None:
        raise HTTPException(status_code=404, detail="not_found")
    return _image(jpeg)
