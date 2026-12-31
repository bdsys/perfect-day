"""Which entries of someone's own diaries have comments or reactions they haven't seen (row 155).

The note on the Diaries page is the sum of these, so the two always agree. An entry's are
seen when its owner opens the entry; opening the diary changes nothing. "Seen" goes up to the
newest thing that was shown, never to the present: a comment's time is when saving it began,
so one still being saved while the page loads would count as seen without being shown. The bell
(services/bell.py) keeps its own time. Only a diary's owner has any. Replies are comments, and
a reaction to a comment is news only on the owner's own (row 166).
Design: docs/superpowers/specs/2026-12-29-new-on-entries-design.md
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import Subquery, and_, func, select, union_all, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    CommentReaction,
    Diary,
    Entry,
    EntryComment,
    EntryReaction,
    EntryTalkView,
    User,
)
from app.services.entry_access import finished_for


class NewTalkOut(BaseModel):
    entry_id: uuid.UUID
    diary_id: uuid.UUID
    title: str | None
    entry_date: date
    entry_end_date: date | None
    comments: int = 0
    reactions: int = 0
    at: datetime = Field(exclude=True)  # of the newest thing said


def _reactions(owner_id: uuid.UUID) -> Subquery:
    """To the entries themselves, and to what *owner_id* said under them."""
    on_comments = (
        select(EntryComment.entry_id, CommentReaction.user_id, CommentReaction.reacted_at)
        .join(CommentReaction, CommentReaction.comment_id == EntryComment.id)
        .where(EntryComment.user_id == owner_id)
    )
    on_entries = select(EntryReaction.entry_id, EntryReaction.user_id, EntryReaction.reacted_at)
    return union_all(on_entries, on_comments).subquery()


async def last_reaction_at(
    db: AsyncSession, entry_id: uuid.UUID, owner_id: uuid.UUID
) -> datetime | None:
    said = _reactions(owner_id)
    return await db.scalar(
        select(func.max(said.c.reacted_at)).where(said.c.entry_id == entry_id)
    )


async def new_on_own_entries(
    db: AsyncSession, owner: User, diary_id: uuid.UUID | None = None
) -> list[NewTalkOut]:
    """The entries with something new to *owner* in their diaries, or in one of them; the
    newest thing said comes first. Kinds they turned off count 0."""
    found: dict[uuid.UUID, NewTalkOut] = {}
    reactions = _reactions(owner.id)
    kinds: tuple[tuple[str, bool, Any, Any, Any], ...] = (
        (
            "comments",
            owner.notify_comments,
            EntryComment,
            EntryComment,
            EntryComment.created_at,
        ),
        ("reactions", owner.notify_reactions, reactions, reactions.c, reactions.c.reacted_at),
    )
    for field, on, source, said, at in kinds:
        if not on:
            continue
        stmt = (
            select(
                Entry.id,
                Entry.diary_id,
                Entry.title,
                Entry.entry_date,
                Entry.entry_end_date,
                func.count(),
                func.max(at),
            )
            .join(source, said.entry_id == Entry.id)
            .join(Diary, Diary.id == Entry.diary_id)
            .outerjoin(
                EntryTalkView,
                and_(EntryTalkView.entry_id == Entry.id, EntryTalkView.user_id == owner.id),
            )
            .where(
                Diary.owner_user_id == owner.id,
                Diary.deleted_at.is_(None),
                Entry.deleted_at.is_(None),
                finished_for(owner.id),
                said.user_id != owner.id,
                # Postgres leaves the NULLs out of greatest().
                at > func.greatest(Diary.owned_since, Diary.talk_seen_at, EntryTalkView.seen_at),
            )
            .group_by(Entry.id)
        )
        if diary_id is not None:
            stmt = stmt.where(Diary.id == diary_id)
        for id_, in_diary, title, start, end, count, last in (await db.execute(stmt)).all():
            line = found.setdefault(
                id_,
                NewTalkOut(
                    entry_id=id_,
                    diary_id=in_diary,
                    title=title,
                    entry_date=start,
                    entry_end_date=end,
                    at=last,
                ),
            )
            setattr(line, field, count)
            line.at = max(line.at, last)
    return sorted(found.values(), key=lambda e: (e.at, e.entry_id), reverse=True)


async def mark_entry_talk_seen(
    db: AsyncSession, user_id: uuid.UUID, entry_id: uuid.UUID, up_to: datetime
) -> None:
    """What was said on this entry up to then is seen. The time never moves back."""
    row = insert(EntryTalkView).values(user_id=user_id, entry_id=entry_id, seen_at=up_to)
    await db.execute(
        row.on_conflict_do_update(
            index_elements=[EntryTalkView.user_id, EntryTalkView.entry_id],
            set_={"seen_at": func.greatest(EntryTalkView.seen_at, row.excluded.seen_at)},
        )
    )
    await db.commit()


async def mark_all_talk_seen(db: AsyncSession, diary_id: uuid.UUID, up_to: datetime) -> None:
    """The diary's owner pressed "Mark all as seen". The time never moves back."""
    await db.execute(
        update(Diary)
        .where(Diary.id == diary_id)
        .values(talk_seen_at=func.greatest(Diary.talk_seen_at, up_to))
        .execution_options(synchronize_session=False)
    )
    await db.commit()
