"""Friends tagged in entries (row 148). A tag opens one entry, never the diary; who may read
it is `entry_access.tagged_in`. Every write of `entry_tags` goes through here. Functions here
do not commit. Design: docs/superpowers/specs/2026-12-28-tagging-design.md.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence

from fastapi import HTTPException
from sqlalchemy import ColumnElement, delete, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models import Diary, DiaryPermission, Entry, EntryTag, User
from app.services.entry_access import PUBLISHED
from app.services.friends import friends_of, hold_friendship
from app.services.profile import has_name, need_a_name

MAX_TAGS = 10  # an entry


def people_in(entry: Entry) -> list[User]:
    """`tags_of` for one entry whose `tag_rows` are loaded."""
    rows = sorted(entry.tag_rows, key=lambda t: (t.created_at, t.user_id))
    return [t.user for t in rows if t.user.deleted_at is None and t.user.hard_delete_after is None]


async def tags_of(
    db: AsyncSession, entry_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, list[User]]:
    """Who is tagged in each entry, first tagged first. Not someone being deleted."""
    found: dict[uuid.UUID, list[User]] = {i: [] for i in entry_ids}
    rows = await db.execute(
        select(EntryTag.entry_id, User)
        .join(User, User.id == EntryTag.user_id)
        .where(
            EntryTag.entry_id.in_(entry_ids),
            User.deleted_at.is_(None),
            User.hard_delete_after.is_(None),
        )
        .order_by(EntryTag.created_at, EntryTag.user_id)
    )
    for entry_id, person in rows:
        found[entry_id].append(person)
    return found


async def taggable(db: AsyncSession, user: User) -> list[User]:
    """*user*'s friends with a name: the ones they tagged lately first, then by name."""
    rows = await db.execute(
        select(EntryTag.user_id, func.max(EntryTag.created_at))
        .where(EntryTag.tagged_by_user_id == user.id)
        .group_by(EntryTag.user_id)
    )
    last = {person: at.timestamp() for person, at in rows}
    named = [p for p in await friends_of(db, user.id) if has_name(p)]
    return sorted(named, key=lambda p: -last.get(p.id, 0))  # stable, so by name after that


async def add_tags(
    db: AsyncSession, entry: Entry, by: User, user_ids: Sequence[uuid.UUID]
) -> None:
    """Tag these friends of *by*, or none of them. The caller holds the entry's row
    (`lock_live_entry`), so two people can't both add the last one."""
    if not user_ids:
        return
    need_a_name(by)
    there = set(await db.scalars(select(EntryTag.user_id).where(EntryTag.entry_id == entry.id)))
    if len(there.union(user_ids)) > MAX_TAGS:
        raise HTTPException(status_code=409, detail="too_many_tags")
    for user_id in sorted(user_ids):  # one lock order for all requests
        if not await hold_friendship(db, by.id, user_id):
            raise HTTPException(status_code=404, detail="not_a_friend")
        if not has_name(await db.get_one(User, user_id)):
            raise HTTPException(status_code=409, detail="friend_has_no_name")
    rows = [{"entry_id": entry.id, "user_id": i, "tagged_by_user_id": by.id} for i in user_ids]
    await db.execute(insert(EntryTag).values(rows).on_conflict_do_nothing())
    await db.refresh(entry, ["tag_rows"])


async def _end(db: AsyncSession, *which) -> bool:
    ended = await db.scalars(delete(EntryTag).where(*which).returning(EntryTag.entry_id))
    return ended.first() is not None


async def remove_tag(db: AsyncSession, entry_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """False when there was none."""
    return await _end(db, EntryTag.entry_id == entry_id, EntryTag.user_id == user_id)


async def end_tags_in_diary(db: AsyncSession, diary_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """They are out of the diary, so out of its entries."""
    inside = select(Entry.id).where(Entry.diary_id == diary_id)
    return await _end(db, EntryTag.user_id == user_id, EntryTag.entry_id.in_(inside))


def _from(user_id: uuid.UUID) -> ColumnElement[bool]:
    """The tags that are *user_id*'s to end: whoever made them in a diary they keep, one in
    the trash too, and those they made anywhere."""
    kept = (
        select(Entry.id)
        .join(Diary, Diary.id == Entry.diary_id)
        .where(Diary.owner_user_id == user_id)
    )
    return or_(EntryTag.tagged_by_user_id == user_id, EntryTag.entry_id.in_(kept))


async def end_tags_from(db: AsyncSession, user_id: uuid.UUID, friend_id: uuid.UUID) -> bool:
    """*user_id* removed this friend."""
    return await _end(db, EntryTag.user_id == friend_id, _from(user_id))


async def count_tags_from(db: AsyncSession, user_id: uuid.UUID) -> dict[uuid.UUID, int]:
    """By person: how many entries removing them would close. Not those a tag opens to nobody
    now, nor those they can read anyway, being in somebody else's diary."""
    diary = aliased(Diary)
    reads_it_anyway = exists().where(
        diary.id == Entry.diary_id,
        diary.owner_user_id != user_id,
        or_(
            diary.owner_user_id == EntryTag.user_id,
            exists().where(
                DiaryPermission.diary_id == diary.id,
                DiaryPermission.user_id == EntryTag.user_id,
            ),
        ),
    )
    rows = await db.execute(
        select(EntryTag.user_id, func.count())
        .join(Entry, Entry.id == EntryTag.entry_id)
        .join(Diary, Diary.id == Entry.diary_id)
        .where(
            _from(user_id),
            Entry.status == PUBLISHED,
            Entry.deleted_at.is_(None),
            Diary.deleted_at.is_(None),
            ~reads_it_anyway,
        )
        .group_by(EntryTag.user_id)
    )
    return {person: n for person, n in rows}
