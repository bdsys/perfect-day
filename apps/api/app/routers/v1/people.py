"""What people in a diary, and friends, may see of each other (rows 121, 122, 147, 148)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import ColumnElement, and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models import Diary, DiaryPermission, Entry, EntryComment, EntryTag, User
from app.routers.v1.profile import _image, _jpeg
from app.services.entry_access import PUBLISHED, finished_for, tagged_in
from app.services.friends import friends_with

router = APIRouter(prefix="/people", tags=["people"])


def _is_in(user_id: InstrumentedAttribute[uuid.UUID] | uuid.UUID) -> ColumnElement[bool]:
    """The person owns the query's Diary or is a member of it."""
    membership = aliased(DiaryPermission)
    return or_(
        Diary.owner_user_id == user_id,
        exists().where(membership.diary_id == Diary.id, membership.user_id == user_id),
    )


def _readable_entry(user_id: uuid.UUID) -> list[ColumnElement[bool]]:
    """For a query with Entry: *user_id* can read it now, being in its diary or tagged."""
    return [
        Entry.deleted_at.is_(None),
        Diary.id == Entry.diary_id,
        Diary.deleted_at.is_(None),
        or_(and_(_is_in(user_id), finished_for(user_id)), tagged_in(user_id)),
    ]


def may_see_picture(user_id: uuid.UUID) -> ColumnElement[bool]:
    """For a query on User: *user_id* may see this person's profile picture. Their own, that
    of someone whose live diary they are in or whose entry they are tagged in, of someone
    who commented on or is tagged in an entry both can read (rows 122 and 148), and a
    friend's (row 147)."""
    owns_a_diary_i_am_in = exists().where(
        Diary.owner_user_id == User.id,
        Diary.deleted_at.is_(None),
        DiaryPermission.diary_id == Diary.id,
        DiaryPermission.user_id == user_id,
    )
    # Both are in the diary now, as its owner or a member, and the comment can be read.
    commented_where_i_am = exists().where(
        EntryComment.user_id == User.id,
        Entry.id == EntryComment.entry_id,
        *_readable_entry(user_id),
        # The writer, not User.id: two levels down, that would be a second, unrelated users.
        or_(_is_in(EntryComment.user_id), tagged_in(EntryComment.user_id)),
    )
    tag = aliased(EntryTag)  # tagged_in has an EntryTag of its own
    tagged_where_i_read = exists().where(
        tag.user_id == User.id,
        Entry.id == tag.entry_id,
        *_readable_entry(user_id),
        Entry.status == PUBLISHED,
    )
    owns_an_entry_i_am_tagged_in = exists().where(
        Diary.owner_user_id == User.id,
        Diary.deleted_at.is_(None),
        Entry.diary_id == Diary.id,
        Entry.deleted_at.is_(None),
        tagged_in(user_id),
    )
    return or_(
        User.id == user_id,
        owns_a_diary_i_am_in,
        commented_where_i_am,
        tagged_where_i_read,
        owns_an_entry_i_am_tagged_in,
        friends_with(user_id),
    )


@router.get("/{user_id}/avatar")
async def get_person_avatar(
    user_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    """The picture of someone the caller may see one of (`may_see_picture`).

    Everyone else gets the same 404 as for a person with no picture, so it says nothing
    about who exists. A missing file changes nothing here: only its owner's own look
    starts the 7 days in which a lost picture is forgotten (row 94).
    """
    person = await db.scalar(select(User).where(User.id == user_id, may_see_picture(user.id)))
    if person is None or person.avatar_s3_key is None or person.avatar_dek_ciphertext is None:
        raise HTTPException(status_code=404, detail="not_found")
    jpeg = await _jpeg(person, person.avatar_s3_key, person.avatar_dek_ciphertext)
    if jpeg is None:
        raise HTTPException(status_code=404, detail="not_found")
    return _image(jpeg)
