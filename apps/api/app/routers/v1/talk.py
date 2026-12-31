"""Reacting to an entry and commenting on it (row 122), and the same with its comments (row 166):
for everyone in the diary, and a friend tagged in the entry (row 148)."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Annotated, NamedTuple

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import AfterValidator, AwareDatetime, BaseModel, Field, model_validator
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.config import get_settings
from app.core.database import get_db
from app.core.text import InputModel
from app.middleware.rate_limit import COMMENT_LIMIT, limiter
from app.models import CommentReaction, Diary, Entry, EntryComment, EntryReaction, User
from app.routers.v1.diaries import _get_diary_or_404
from app.routers.v1.entries import lock_live_entry
from app.services.entry_access import can_see, is_finished, may_edit
from app.services.mentions import MAX_MENTIONS, mention, mentionable, mentions_in
from app.services.new_talk import (
    NewTalkOut,
    last_reaction_at,
    mark_all_talk_seen,
    mark_entry_talk_seen,
    new_on_own_entries,
)
from app.services.profile import member_name, need_a_name
from app.services.tagged_entry import diary_of_tagged, guests
from app.services.talk import (
    COMMENT_MAX_CHARS,
    CommentOut,
    Cursor,
    ReactionKind,
    ReactionOut,
    TalkOut,
    comment_out,
    comment_reactions_for,
    comments_page,
    cursor_at,
    reactions_for,
)

router = APIRouter(prefix="/entries/{entry_id}", tags=["talk"])
own_diary = APIRouter(prefix="/diaries/{diary_id}/talk", tags=["talk"])


def _clean_body(body: str) -> str:
    body = body.strip()
    if len(body) > COMMENT_MAX_CHARS:
        raise ValueError(f"a comment can have up to {COMMENT_MAX_CHARS} characters")
    return body


def _clean_slug(slug: str | None) -> str | None:
    if slug is None:
        return None
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", slug):
        raise ValueError("not a GIF's short name")
    # In search results the name has an ending that stands for what was searched for. Kept, it
    # would tell KLIPY that search each time somebody opens the GIF.
    if re.search(r"--k[A-Za-z0-9]{8}$", slug):
        raise ValueError("send the plain name, without the ending from search")
    return slug


class SeenIn(BaseModel):
    up_to: AwareDatetime

    @property
    def until(self) -> datetime:
        """Never ahead: what is said later stays new."""
        return min(self.up_to, datetime.now(UTC))


class NewOut(BaseModel):
    as_of: datetime | None  # send back to "Mark all as seen"; None: nothing new
    entries: list[NewTalkOut]


class ReactionIn(BaseModel):
    kind: ReactionKind


class PickIn(InputModel):
    user_id: uuid.UUID
    opens: bool = False  # they were told that this opens the entry to the person


class CommentIn(InputModel):
    body: Annotated[str, AfterValidator(_clean_body)] = ""
    gif_slug: Annotated[str | None, AfterValidator(_clean_slug)] = None
    mentions: Annotated[list[PickIn], Field(max_length=MAX_MENTIONS)] = []
    reply_to: uuid.UUID | None = None

    @model_validator(mode="after")
    def _says_something(self) -> CommentIn:
        if not self.body and self.gif_slug is None:
            raise ValueError("a comment needs words or a GIF")
        return self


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
    db: AsyncSession,
    entry_id: uuid.UUID,
    comment_id: uuid.UUID,
    error: HTTPException,
    *,
    hold: bool = False,
) -> EntryComment:
    """*hold*: it can't be deleted until the commit, so that what is put under it has a place."""
    stmt = select(EntryComment).where(
        EntryComment.id == comment_id, EntryComment.entry_id == entry_id
    )
    comment = await db.scalar(stmt.with_for_update(read=True, key_share=True) if hold else stmt)
    if comment is None:
        raise error
    return comment


@router.get("/talk", response_model=TalkOut)
async def get_talk(
    before: str | None = None,
    target: Target = Depends(_finished_entry),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> TalkOut:
    """Who reacted, and the comments with the newest activity. `before` is the `earlier` of the
    answer before."""
    entry_id, diary, inside, editing = target
    owns_it = diary.owner_user_id == user.id
    # Before the reactions are read, so that every one up to it is shown.
    first = owns_it and before is None
    reacted_at = await last_reaction_at(db, entry_id, user.id) if first else None
    older_than = None
    if before is not None:
        try:
            if "~" in before:
                older_than = Cursor.read(before)
            else:
                older_than = await cursor_at(db, entry_id, uuid.UUID(before))
        except ValueError:
            older_than = None
        if older_than is None:
            raise HTTPException(status_code=400, detail="invalid_cursor")
    page = await comments_page(db, entry_id, before=older_than)
    ids = [c.id for c, _ in page.comments]
    mentions = await mentions_in(db, ids)
    on_comments = await comment_reactions_for(db, ids, user)
    as_of = None
    if owns_it and before is None:
        shown = [c.created_at for c, _ in page.comments] + ([reacted_at] if reacted_at else [])
        as_of = max(shown, default=None)
    return TalkOut(
        diary_name=diary.name if inside else None,
        guests=(await guests(db, [entry_id], diary, user))[entry_id],
        reactions=(await reactions_for(db, [entry_id], user)).get(entry_id, []),
        comments=[
            comment_out(c, author, diary, user, mentions[c.id], on_comments.get(c.id, []))
            for c, author in page.comments
        ],
        has_earlier=page.earlier is not None,
        earlier=str(page.earlier) if page.earlier else None,
        gif_key=get_settings().klipy_app_key or None,
        can_tag=editing,
        as_of=as_of,
    )


@router.post("/talk/seen", status_code=status.HTTP_204_NO_CONTENT)
async def mark_seen(
    body: SeenIn,
    target: Target = Depends(_finished_entry),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    """The diary's owner has this entry's comments on screen, as they were at `up_to` (the
    talk's `as_of`). Nothing is kept about anyone else."""
    if target.diary.owner_user_id == user.id:
        await mark_entry_talk_seen(db, user.id, target.entry_id, body.until)


@own_diary.get("/new", response_model=NewOut)
async def list_new(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> NewOut:
    """Which entries have comments or reactions the diary's owner hasn't seen (row 155).
    None for anyone else in it."""
    diary, _ = await _get_diary_or_404(diary_id, user, db)
    mine = diary.owner_user_id == user.id
    entries = await new_on_own_entries(db, user, diary_id) if mine else []
    return NewOut(as_of=entries[0].at if entries else None, entries=entries)


@own_diary.post("/seen", status_code=status.HTTP_204_NO_CONTENT)
async def mark_all_seen(
    diary_id: uuid.UUID,
    body: SeenIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    """The button "Mark all as seen": everything said up to `up_to` (the list's `as_of`)."""
    diary, _ = await _get_diary_or_404(diary_id, user, db)
    if diary.owner_user_id == user.id:
        await mark_all_talk_seen(db, diary_id, body.until)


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
    if body.reply_to is not None:
        gone = HTTPException(status_code=409, detail="comment_deleted")
        above = await _comment_or(db, entry_id, body.reply_to, gone, hold=True)
        if above.reply_to_id is not None:
            raise HTTPException(status_code=422, detail="reply_to_a_reply")
    comment = EntryComment(
        entry_id=entry_id,
        user_id=user.id,
        body=body.body,
        gif_slug=body.gif_slug,
        reply_to_id=body.reply_to,
    )
    db.add(comment)
    await db.flush()
    picks = {p.user_id: p.opens for p in body.mentions}
    names = await mention(db, comment, user, picks, may_edit=editing)
    await db.commit()
    return comment_out(comment, user, diary, user, names, [])


@router.get("/mentionable", response_model=list[MentionableOut])
async def list_mentionable(
    target: Target = Depends(_finished_entry),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[MentionableOut]:
    """Whom the caller can pick with @ in a comment here (row 151)."""
    offered = await mentionable(db, target.entry_id, user, may_edit=target.may_edit)
    return [MentionableOut(id=p.id, name=member_name(p), opens=opens) for p, opens in offered]


@router.delete("/comments/{comment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_comment(
    comment_id: uuid.UUID,
    target: Target = Depends(_finished_entry),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    """The writer deletes their own; the diary's owner deletes any. Its replies go with it,
    whoever wrote them (Andrew, row 166)."""
    entry_id, diary, *_ = target
    gone = HTTPException(status_code=404, detail="not_found")
    comment = await _comment_or(db, entry_id, comment_id, gone)
    if user.id not in (comment.user_id, diary.owner_user_id):
        raise HTTPException(status_code=403, detail="forbidden")
    await db.delete(comment)
    await db.commit()


@router.put("/comments/{comment_id}/reaction", response_model=list[ReactionOut])
async def put_comment_reaction(
    comment_id: uuid.UUID,
    body: ReactionIn,
    target: Target = Depends(_finished_entry),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[ReactionOut]:
    """React to a comment or a reply, or pick another reaction, which keeps the time."""
    need_a_name(user)
    gone = HTTPException(status_code=404, detail="not_found")
    await _comment_or(db, target.entry_id, comment_id, gone, hold=True)
    await db.execute(
        insert(CommentReaction)
        .values(comment_id=comment_id, user_id=user.id, kind=body.kind)
        .on_conflict_do_update(index_elements=["comment_id", "user_id"], set_={"kind": body.kind})
    )
    await db.commit()
    return (await comment_reactions_for(db, [comment_id], user)).get(comment_id, [])


@router.delete("/comments/{comment_id}/reaction", response_model=list[ReactionOut])
async def delete_comment_reaction(
    comment_id: uuid.UUID,
    target: Target = Depends(_finished_entry),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[ReactionOut]:
    gone = HTTPException(status_code=404, detail="not_found")
    await _comment_or(db, target.entry_id, comment_id, gone)
    await db.execute(
        delete(CommentReaction).where(
            CommentReaction.comment_id == comment_id, CommentReaction.user_id == user.id
        )
    )
    await db.commit()
    return (await comment_reactions_for(db, [comment_id], user)).get(comment_id, [])
