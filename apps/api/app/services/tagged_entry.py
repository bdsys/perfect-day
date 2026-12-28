"""An entry as a friend tagged in it gets it, who isn't in the diary (row 148).

An allow list, like viewer_entry.py: a field that isn't named here never leaves the API for
them. They get the day, not the diary: not its name or id, nor how old the child was.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from datetime import date, datetime
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Diary, DiaryPermission, Entry, User
from app.services.entry_access import tagged_in
from app.services.profile import PersonOut, member_name, member_out
from app.services.tags import tags_of
from app.services.viewer_entry import (
    ViewerEnrichmentOut,
    ViewerLocationOut,
    ViewerPhotoOut,
    viewer_entry,
)

if TYPE_CHECKING:
    from app.routers.v1.entries import EntryOut


class TaggedEntryOut(BaseModel):
    id: uuid.UUID
    owner: PersonOut
    entry_date: date
    entry_end_date: date | None
    title: str | None
    body_markdown: str | None
    published_at: datetime | None
    photos: list[ViewerPhotoOut]
    enrichments: list[ViewerEnrichmentOut]
    location: ViewerLocationOut | None
    can_edit: Literal[False]
    temperature_unit: Literal["F", "C"] | None
    tags: list[PersonOut]
    tagged: Literal[True] = True


def tagged_entry(entry: EntryOut, owner: User) -> TaggedEntryOut:
    """*entry* with only what a tagged friend may have."""
    return TaggedEntryOut.model_validate(
        {**viewer_entry(entry).model_dump(), "owner": member_out(owner)}
    )


async def diary_of_tagged(db: AsyncSession, entry_id: uuid.UUID, user: User) -> Diary | None:
    """The entry's diary, when a tag opens the entry to *user*. The diary itself stays
    closed: nothing of it may be sent to them."""
    return await db.scalar(
        select(Diary)
        .join(Entry, Entry.diary_id == Diary.id)
        .where(
            Entry.id == entry_id,
            Entry.deleted_at.is_(None),
            Diary.deleted_at.is_(None),
            tagged_in(user.id),
        )
    )


async def guests(
    db: AsyncSession, entry_ids: Collection[uuid.UUID], diary: Diary, caller: User
) -> dict[uuid.UUID, list[str]]:
    """For entries of *diary*: the names of the people tagged who aren't in the diary, the
    caller left out."""
    inside = select(DiaryPermission.user_id).where(DiaryPermission.diary_id == diary.id)
    known = {caller.id, diary.owner_user_id, *await db.scalars(inside)}
    tagged = await tags_of(db, entry_ids)
    return {i: [member_name(p) for p in tagged[i] if p.id not in known] for i in entry_ids}
