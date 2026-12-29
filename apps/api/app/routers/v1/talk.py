"""Reacting to an entry and commenting on it (row 122): for everyone in the diary, and a friend
tagged in the entry (row 148)."""

from __future__ import annotations

import uuid
from typing import Annotated, NamedTuple

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import AfterValidator, BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.core.text import InputModel
from app.middleware.rate_limit import COMMENT_LIMIT, limiter
from app.models import Diary, Entry, EntryComment, EntryReaction, User
from app.routers.v1.diaries import _get_diary_or_404
from app.routers.v1.entries import lock_live_entry
from app.services.entry_access import can_see, is_finished, may_edit
from app.services.mentions import MAX_MENTIONS, mention, mentionable, mentions_in
from app.services.profile import member_name, need_a_name
from app.services.tagged_entry import diary_of_tagged, guests
from app.services.talk import (
    COMMENT_MAX_CHARS,
    CommentOut,
    ReactionKind,
    ReactionOut,
    TalkOut,
    comment_out,
    comments_page,
    reactions_for,
)

router = APIRouter(prefix="/entries/{entry_id}", tags=["talk"])


def _clean_body(body: str) -> str:
    body = body.strip()
    if not 1 <= len(body) <= COMMENT_MAX_CHARS:
        raise ValueError(f"a comment must be 1 to {COMMENT_MAX_CHARS} characters")
    return body


class ReactionIn(BaseModel):
    kind: ReactionKind


class PickIn(InputModel):
    user_id: uuid.UUID
    opens: bool = False  # they were told that this opens the entry to the person


class CommentIn(InputModel):
    body: Annotated[str, AfterValidator(_clean_body)]
    mentions: Annotated[list[PickIn], Field(max_length=MAX_MENTIONS)] = []


class MentionableOut(BaseModel):
    id: uuid.UUID
    name: str
    opens: bool  # picking them tags them in the entry, which opens it to them


class Target(NamedTuple):
    entry_id: uuid.UUID
    diary: Diary
    inside: bool  # False: a tagged friend (row 148), who is told nothing of the diary
    may_edit: bool


async def _finished_entry(
    entry_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Target:
    """The entry and its diary, for anyone who can see it. A draft can't be talked about: for
    that, and an entry they can't see, this is the same 404 as for an outsider."""
    found = (
        await db.execute(
            select(Entry.diary_id, Entry.status).where(
                Entry.id == entry_id, Entry.deleted_at.is_(None)
            )
        )
    ).one_or_none()
    if found is None or not is_finished(found.status):
        raise HTTPException(status_code=404, detail="not_found")
    try:
        diary, role = await _get_diary_or_404(found.diary_id, user, db)
    except HTTPException as refused:
        opened = await diary_of_tagged(db, entry_id, user)
        if opened is None:
            raise refused from None
        return Target(entry_id, opened, inside=False, may_edit=False)
    if not can_see(role, found.status):
        raise HTTPException(status_code=404, detail="not_found")
    return Target(entry_id, diary, inside=True, may_edit=may_edit(role))


async def _comment_or(
    db: AsyncSession, entry_id: uuid.UUID, comment_id: uuid.UUID, error: HTTPException
) -> EntryComment:
    comment = await db.scalar(
        select(EntryComment).where(
            EntryComment.id == comment_id, EntryComment.entry_id == entry_id
        )
    )
    if comment is None:
        raise error
    return comment


@router.get("/talk", response_model=TalkOut)
async def get_talk(
    before: uuid.UUID | None = None,
    target: Target = Depends(_finished_entry),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> TalkOut:
    """Who reacted, and the newest comments. `before` is the oldest comment already shown."""
    entry_id, diary, inside, editing = target
    older_than = None
    if before is not None:
        gone = HTTPException(status_code=400, detail="invalid_cursor")
        older_than = await _comment_or(db, entry_id, before, gone)
    comments, has_earlier = await comments_page(db, entry_id, before=older_than)
    mentions = await mentions_in(db, [c.id for c, _ in comments])
    return TalkOut(
        diary_name=diary.name if inside else None,
        guests=(await guests(db, [entry_id], diary, user))[entry_id],
        reactions=(await reactions_for(db, [entry_id], user)).get(entry_id, []),
        comments=[comment_out(c, author, diary, user, mentions[c.id]) for c, author in comments],
        has_earlier=has_earlier,
        can_tag=editing,
    )


@router.put("/reaction", response_model=list[ReactionOut])
async def put_reaction(
    body: ReactionIn,
    target: Target = Depends(_finished_entry),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[ReactionOut]:
    """React, or pick another reaction. Changing keeps the time, so it isn't news again."""
    entry_id = target.entry_id
    need_a_name(user)
    await db.execute(
        insert(EntryReaction)
        .values(entry_id=entry_id, user_id=user.id, kind=body.kind)
        .on_conflict_do_update(index_elements=["entry_id", "user_id"], set_={"kind": body.kind})
    )
    await db.commit()
    return (await reactions_for(db, [entry_id], user)).get(entry_id, [])


@router.delete("/reaction", response_model=list[ReactionOut])
async def delete_reaction(
    target: Target = Depends(_finished_entry),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[ReactionOut]:
    entry_id = target.entry_id
    await db.execute(
        delete(EntryReaction).where(
            EntryReaction.entry_id == entry_id, EntryReaction.user_id == user.id
        )
    )
    await db.commit()
    return (await reactions_for(db, [entry_id], user)).get(entry_id, [])


@router.post("/comments", response_model=CommentOut, status_code=status.HTTP_201_CREATED)
@limiter.shared_limit(COMMENT_LIMIT, scope="comments")
async def post_comment(
    request: Request,
    body: CommentIn,
    target: Target = Depends(_finished_entry),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> CommentOut:
    entry_id, diary, _, editing = target
    need_a_name(user)
    if body.mentions:
        await lock_live_entry(db, entry_id)  # who may see it stays as it is until the commit
    comment = EntryComment(entry_id=entry_id, user_id=user.id, body=body.body)
    db.add(comment)
    await db.flush()
    picks = {p.user_id: p.opens for p in body.mentions}
    names = await mention(db, comment, user, picks, may_edit=editing)
    await db.commit()
    return comment_out(comment, user, diary, user, names)


@router.get("/mentionable", response_model=list[MentionableOut])
async def list_mentionable(
    target: Target = Depends(_finished_entry),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[MentionableOut]:
    """Whom the caller can pick with @ in a comment here (row 150)."""
    offered = await mentionable(db, target.entry_id, user, may_edit=target.may_edit)
    return [MentionableOut(id=p.id, name=member_name(p), opens=opens) for p, opens in offered]


@router.delete("/comments/{comment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_comment(
    comment_id: uuid.UUID,
    target: Target = Depends(_finished_entry),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    """The writer deletes their own; the diary's owner deletes any."""
    entry_id, diary, *_ = target
    gone = HTTPException(status_code=404, detail="not_found")
    comment = await _comment_or(db, entry_id, comment_id, gone)
    if user.id not in (comment.user_id, diary.owner_user_id):
        raise HTTPException(status_code=403, detail="forbidden")
    await db.delete(comment)
    await db.commit()
