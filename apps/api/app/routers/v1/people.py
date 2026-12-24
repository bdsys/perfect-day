"""What people in a diary may see of each other (rows 121 and 122)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import ColumnElement, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models import Diary, DiaryPermission, Entry, EntryComment, User
from app.routers.v1.profile import _image, _jpeg
from app.services.entry_access import finished_for

router = APIRouter(prefix="/people", tags=["people"])


def _is_in(user_id: InstrumentedAttribute[uuid.UUID] | uuid.UUID) -> ColumnElement[bool]:
    """The person owns the query's Diary or is a member of it."""
    membership = aliased(DiaryPermission)
    return or_(
        Diary.owner_user_id == user_id,
        exists().where(membership.diary_id == Diary.id, membership.user_id == user_id),
    )


@router.get("/{user_id}/avatar")
async def get_person_avatar(
    user_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    """The picture of someone whose live diary the caller is in, of someone whose comment
    the caller can read there (row 122), or the caller's own.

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
    # Both are in the diary now, as its owner or a member, and the comment can be read.
    commented_where_i_am = exists().where(
        EntryComment.user_id == User.id,
        Entry.id == EntryComment.entry_id,
        finished_for(user.id),
        Entry.deleted_at.is_(None),
        Diary.id == Entry.diary_id,
        Diary.deleted_at.is_(None),
        # The writer, not User.id: two levels down, that would be a second, unrelated users.
        _is_in(EntryComment.user_id),
        _is_in(user.id),
    )
    person = await db.scalar(
        select(User).where(
            User.id == user_id,
            or_(User.id == user.id, owns_a_diary_i_am_in, commented_where_i_am),
        )
    )
    if person is None or person.avatar_s3_key is None or person.avatar_dek_ciphertext is None:
        raise HTTPException(status_code=404, detail="not_found")
    jpeg = await _jpeg(person, person.avatar_s3_key, person.avatar_dek_ciphertext)
    if jpeg is None:
        raise HTTPException(status_code=404, detail="not_found")
    return _image(jpeg)
