"""Reactions and comments on published entries (row 122); "talk" is both together.

Everyone in the diary sees them, with who wrote them. A person's name here is their display
name or "Someone", never their email: people in a diary don't know each other's addresses.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime
from typing import Literal, cast

from pydantic import BaseModel
from sqlalchemy import func, literal, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Diary, EntryComment, EntryReaction, User
from app.services.profile import PersonOut, member_name, member_out

COMMENTS_PAGE = 50
COMMENT_MAX_CHARS = 2000

ReactionKind = Literal["like", "love", "laugh", "cry", "yay"]


class ReactionOut(BaseModel):
    kind: ReactionKind
    name: str
    mine: bool


class CommentOut(BaseModel):
    id: uuid.UUID
    author: PersonOut
    body: str  # may be empty when there is a GIF
    gif_slug: str | None  # its short name at KLIPY; the browser fetches it, on a tap (row 149)
    mentions: list[str]  # names in the text that were picked with @ (row 151)
    created_at: datetime
    can_delete: bool  # the writer's own, or the caller owns the diary


class TalkOut(BaseModel):
    diary_name: str | None  # None for a tagged friend, who isn't in the diary
    guests: list[str]  # tagged and not in the diary: they read the comments too (row 148)
    reactions: list[ReactionOut]
    comments: list[CommentOut]  # oldest first
    has_earlier: bool
    gif_key: str | None  # for KLIPY; None: GIFs are off
    can_tag: bool  # the caller may change who is tagged in the entry
    # Of the newest thing shown; the diary's owner sends it back to `/talk/seen` (row 155).
    as_of: datetime | None


class TalkCounts(BaseModel):
    reactions: int = 0
    comments: int = 0


def comment_out(
    comment: EntryComment, author: User, diary: Diary, caller: User, mentions: list[str]
) -> CommentOut:
    return CommentOut(
        id=comment.id,
        author=member_out(author),
        body=comment.body,
        gif_slug=comment.gif_slug,
        mentions=mentions,
        created_at=comment.created_at,
        can_delete=caller.id in (comment.user_id, diary.owner_user_id),
    )


async def reactions_for(
    db: AsyncSession, entry_ids: list[uuid.UUID], caller: User
) -> dict[uuid.UUID, list[ReactionOut]]:
    """Who reacted to each entry, first to react first. Entries with none give []."""
    found: dict[uuid.UUID, list[ReactionOut]] = defaultdict(list)
    if entry_ids:
        rows = await db.execute(
            select(EntryReaction, User)
            .join(User, User.id == EntryReaction.user_id)
            .where(EntryReaction.entry_id.in_(entry_ids))
            .order_by(EntryReaction.reacted_at, EntryReaction.user_id)
        )
        for reaction, person in rows.all():
            found[reaction.entry_id].append(
                ReactionOut(
                    kind=cast(ReactionKind, reaction.kind),
                    name=member_name(person),
                    mine=person.id == caller.id,
                )
            )
    return found


async def talk_counts(
    db: AsyncSession, entry_ids: list[uuid.UUID]
) -> dict[uuid.UUID, TalkCounts]:
    """How many reactions and comments each entry has."""
    counts = {entry_id: TalkCounts() for entry_id in entry_ids}
    if entry_ids:
        for field, model in (("reactions", EntryReaction), ("comments", EntryComment)):
            rows = await db.execute(
                select(model.entry_id, func.count())
                .where(model.entry_id.in_(entry_ids))
                .group_by(model.entry_id)
            )
            for entry_id, n in rows.all():
                setattr(counts[entry_id], field, n)
    return counts


async def comments_page(
    db: AsyncSession, entry_id: uuid.UUID, *, before: EntryComment | None
) -> tuple[list[tuple[EntryComment, User]], bool]:
    """The newest comments (or the newest ones older than *before*), oldest first, and
    whether there are earlier ones still."""
    stmt = (
        select(EntryComment, User)
        .join(User, User.id == EntryComment.user_id)
        .where(EntryComment.entry_id == entry_id)
        .order_by(EntryComment.created_at.desc(), EntryComment.id.desc())
        .limit(COMMENTS_PAGE + 1)
    )
    if before is not None:
        stmt = stmt.where(
            tuple_(EntryComment.created_at, EntryComment.id)
            < tuple_(literal(before.created_at), literal(before.id))
        )
    rows = [(comment, author) for comment, author in (await db.execute(stmt)).all()]
    return rows[:COMMENTS_PAGE][::-1], len(rows) > COMMENTS_PAGE
