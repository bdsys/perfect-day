"""Reactions and comments on published entries (row 122), and replies to comments and reactions
on those (row 166); "talk" is all of it.

Everyone in the diary sees them, with who wrote them. A person's name here is their display
name or "Someone", never their email: people in a diary don't know each other's addresses.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime
from typing import Any, Literal, NamedTuple, cast

from pydantic import BaseModel
from sqlalchemy import ColumnElement, func, literal, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models import CommentReaction, Diary, EntryComment, EntryReaction, User
from app.services.profile import PersonOut, member_name, member_out

COMMENTS_PAGE = 50  # with all their replies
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
    reply_to: uuid.UUID | None  # the comment it is under
    reactions: list[ReactionOut]


class TalkOut(BaseModel):
    diary_name: str | None  # None for a tagged friend, who isn't in the diary
    guests: list[str]  # tagged and not in the diary: they read the comments too (row 148)
    reactions: list[ReactionOut]
    comments: list[CommentOut]  # oldest first, each with its replies after it
    has_earlier: bool  # for a page open since before row 166; the same as `earlier`
    earlier: str | None  # asks for those, as `before`
    gif_key: str | None  # for KLIPY; None: GIFs are off
    can_tag: bool  # the caller may change who is tagged in the entry
    # Of the newest thing shown; the diary's owner sends it back to `/talk/seen` (row 155).
    as_of: datetime | None


class TalkCounts(BaseModel):
    reactions: int = 0
    comments: int = 0


def comment_out(
    comment: EntryComment,
    author: User,
    diary: Diary,
    caller: User,
    mentions: list[str],
    reactions: list[ReactionOut],
) -> CommentOut:
    return CommentOut(
        id=comment.id,
        author=member_out(author),
        body=comment.body,
        gif_slug=comment.gif_slug,
        mentions=mentions,
        created_at=comment.created_at,
        can_delete=caller.id in (comment.user_id, diary.owner_user_id),
        reply_to=comment.reply_to_id,
        reactions=reactions,
    )


async def _reactions(
    db: AsyncSession, model: Any, on: Any, ids: list[uuid.UUID], caller: User
) -> dict[uuid.UUID, list[ReactionOut]]:
    found: dict[uuid.UUID, list[ReactionOut]] = defaultdict(list)
    if ids:
        rows = await db.execute(
            select(on, model.kind, User)
            .join(User, User.id == model.user_id)
            .where(on.in_(ids))
            .order_by(model.reacted_at, model.user_id)
        )
        for id_, kind, person in rows.all():
            found[id_].append(
                ReactionOut(
                    kind=cast(ReactionKind, kind),
                    name=member_name(person),
                    mine=person.id == caller.id,
                )
            )
    return found


async def reactions_for(
    db: AsyncSession, entry_ids: list[uuid.UUID], caller: User
) -> dict[uuid.UUID, list[ReactionOut]]:
    """Who reacted to each entry, first to react first. Entries with none give []."""
    return await _reactions(db, EntryReaction, EntryReaction.entry_id, entry_ids, caller)


async def comment_reactions_for(
    db: AsyncSession, comment_ids: list[uuid.UUID], caller: User
) -> dict[uuid.UUID, list[ReactionOut]]:
    """The same for comments and replies."""
    on = CommentReaction.comment_id
    return await _reactions(db, CommentReaction, on, comment_ids, caller)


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


def _last_said() -> ColumnElement[datetime]:
    """When a comment was written, answered or reacted to last, replies included."""
    under, reacted = aliased(EntryComment), aliased(EntryComment)
    reply = select(func.max(under.created_at)).where(under.reply_to_id == EntryComment.id)
    reaction = (
        select(func.max(CommentReaction.reacted_at))
        .join(reacted, reacted.id == CommentReaction.comment_id)
        .where(or_(reacted.id == EntryComment.id, reacted.reply_to_id == EntryComment.id))
    )
    # Postgres leaves the NULLs out of greatest().
    return func.greatest(
        EntryComment.created_at,
        reply.correlate(EntryComment).scalar_subquery(),
        reaction.correlate(EntryComment).scalar_subquery(),
    )


class CommentsPage(NamedTuple):
    comments: list[tuple[EntryComment, User]]  # oldest first, each with its replies after it
    earlier: Cursor | None  # asks for the next page


class Cursor(NamedTuple):
    """The last of a page: the comment that has been quiet longest, and since when. With the
    time, so that it still works when that comment is answered or deleted meanwhile."""

    at: datetime
    id: uuid.UUID

    def __str__(self) -> str:
        return f"{self.at.isoformat()}~{self.id}"

    @classmethod
    def read(cls, text: str) -> Cursor:
        """ValueError if it isn't one."""
        at, _, id_ = text.partition("~")
        when = datetime.fromisoformat(at)
        if when.tzinfo is None:
            raise ValueError("no time zone")
        return cls(when, uuid.UUID(id_))


async def cursor_at(db: AsyncSession, entry_id: uuid.UUID, comment_id: uuid.UUID) -> Cursor | None:
    """For a page left open since before replies (row 166): it sends the oldest comment's id."""
    at = await db.scalar(
        select(_last_said()).where(
            EntryComment.id == comment_id, EntryComment.entry_id == entry_id
        )
    )
    return Cursor(at, comment_id) if at else None


async def comments_page(
    db: AsyncSession, entry_id: uuid.UUID, *, before: Cursor | None
) -> CommentsPage:
    """The comments with the newest activity, or the next ones after *before*, with all their
    replies. By activity, so that a new reply to an old comment is always on the first page."""
    last = _last_said()
    stmt = (
        select(EntryComment, User, last)
        .join(User, User.id == EntryComment.user_id)
        .where(EntryComment.entry_id == entry_id, EntryComment.reply_to_id.is_(None))
        .order_by(last.desc(), EntryComment.id.desc())
        .limit(COMMENTS_PAGE + 1)
    )
    if before is not None:
        stmt = stmt.where(
            tuple_(last, EntryComment.id) < tuple_(literal(before.at), literal(before.id))
        )
    rows = (await db.execute(stmt)).all()
    earlier = None
    if len(rows) > COMMENTS_PAGE:
        comment, _, at = rows[COMMENTS_PAGE - 1]
        earlier = Cursor(at, comment.id)
    shown = [(comment, author) for comment, author, _ in rows[:COMMENTS_PAGE]]
    shown.sort(key=lambda row: (row[0].created_at, row[0].id))
    under: dict[uuid.UUID | None, list[tuple[EntryComment, User]]] = defaultdict(list)
    if shown:
        replies = await db.execute(
            select(EntryComment, User)
            .join(User, User.id == EntryComment.user_id)
            .where(EntryComment.reply_to_id.in_([comment.id for comment, _ in shown]))
            .order_by(EntryComment.created_at, EntryComment.id)
        )
        for reply, author in replies.all():
            under[reply.reply_to_id].append((reply, author))
    threads = [one for row in shown for one in (row, *under[row[0].id])]
    return CommentsPage(threads, earlier)
