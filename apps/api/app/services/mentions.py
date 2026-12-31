"""@ in comments (row 151): whom a person may mention, and whom that tags in the entry.
Functions here do not commit. Design: docs/superpowers/specs/2026-12-28-tag-names-design.md.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection

from fastapi import HTTPException
from sqlalchemy import and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models import (
    CommentMention,
    CommentReaction,
    Diary,
    DiaryPermission,
    Entry,
    EntryComment,
    EntryReaction,
    EntryTag,
    User,
)
from app.services.entry_access import PUBLISHED, seen_by_member, tagged_in
from app.services.profile import has_name, member_name
from app.services.read_only import is_diary_read_only
from app.services.tags import add_tags, taggable

MAX_MENTIONS = 10  # a comment

# A person, and whether picking them opens the entry to them.
Offered = tuple[User, bool]


async def mentionable(
    db: AsyncSession, entry_id: uuid.UUID, user: User, *, may_edit: bool
) -> list[Offered]:
    """Whom *user*, who sees this entry, is offered. Only the owner sees everybody in a diary by
    name; anyone else gets the names they see on this entry already. Somebody who may edit gets
    their friends too, and picking one who can't see the entry tags them in it."""
    person = aliased(User)
    member = exists().where(
        DiaryPermission.diary_id == Diary.id, DiaryPermission.user_id == person.id
    )
    named_here = or_(
        Diary.owner_user_id.in_([user.id, person.id]),
        *(
            exists().where(row.entry_id == Entry.id, row.user_id == person.id)
            for row in (EntryTag, EntryComment, EntryReaction)
        ),
        exists().where(
            CommentReaction.comment_id == EntryComment.id,
            EntryComment.entry_id == Entry.id,
            CommentReaction.user_id == person.id,
        ),
    )
    rows = await db.execute(
        select(person, named_here)
        .select_from(person)
        .join(Entry, Entry.id == entry_id)
        .join(Diary, Diary.id == Entry.diary_id)
        .where(
            person.id != user.id,
            person.deleted_at.is_(None),
            person.hard_delete_after.is_(None),
            or_(
                and_(or_(Diary.owner_user_id == person.id, member), seen_by_member(person.id)),
                tagged_in(person.id),
            ),
        )
    )
    readers = {p.id: (p, named) for p, named in rows}
    offered = [p for p, named in readers.values() if named and has_name(p)]
    offered.sort(key=lambda p: member_name(p).lower())
    if not may_edit:
        return [(p, False) for p in offered]
    known = {p.id for p in offered}
    others = [p for p in await taggable(db, user) if p.id not in known]
    can_open = await _can_open(db, entry_id)
    return [
        *((p, False) for p in offered),
        *((p, False) for p in others if p.id in readers),
        *((p, True) for p in others if can_open and p.id not in readers),
    ]


async def _can_open(db: AsyncSession, entry_id: uuid.UUID) -> bool:
    """A tag opens only a published entry, and a diary over its plan takes no new ones."""
    row = (
        await db.execute(
            select(Entry.status, Diary)
            .join(Diary, Diary.id == Entry.diary_id)
            .where(Entry.id == entry_id)
        )
    ).one()
    return row.status == PUBLISHED and not await is_diary_read_only(db, row.Diary)


async def mention(
    db: AsyncSession,
    comment: EntryComment,
    by: User,
    picks: dict[uuid.UUID, bool],
    *,
    may_edit: bool,
) -> list[str]:
    """Mention these people in a new comment, or none: *picks* says for each whether *by* was
    told that it opens the entry to them. The caller holds the entry's row. Returns the names."""
    if not picks:
        return []
    offered = {
        p.id: (p, opens)
        for p, opens in await mentionable(db, comment.entry_id, by, may_edit=may_edit)
    }
    opens_to = [i for i in picks if i in offered and offered[i][1]]
    if picks.keys() - offered.keys() or any(not picks[i] for i in opens_to):
        raise HTTPException(status_code=409, detail="mentions_changed")
    await add_tags(db, await db.get_one(Entry, comment.entry_id), by, opens_to)
    names = [member_name(offered[i][0]) for i in picks]
    db.add_all(
        CommentMention(comment_id=comment.id, user_id=i, name=name)
        for i, name in zip(picks, names, strict=True)
    )
    return names


async def mentions_in(
    db: AsyncSession, comment_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, list[str]]:
    """The names mentioned in each comment, as they were written."""
    found: dict[uuid.UUID, list[str]] = {i: [] for i in comment_ids}
    rows = await db.execute(
        select(CommentMention.comment_id, CommentMention.name)
        .where(CommentMention.comment_id.in_(comment_ids))
        .order_by(CommentMention.name)
    )
    for comment_id, name in rows:
        found[comment_id].append(name)
    return found
