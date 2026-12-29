"""The Feed (row 121): entries of the diaries other people share with the caller, and entries
they are tagged in (row 148)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models import Diary, DiaryPermission, Entry, EntryPhoto, User
from app.routers.v1.diaries import _get_diary_or_404
from app.services.bell import mark_own_diary_seen, new_notices
from app.services.child_age import entry_child_age
from app.services.entry_access import JUST_US
from app.services.feed import (
    FEED_PAGE,
    feed_places,
    mark_seen,
    new_by_tag,
    new_counts,
    new_entry_ids,
    new_photos,
    new_photos_by_tag,
    shown_photo_ids,
    tagged_in_any,
)
from app.services.last_looked import record_feed_look, record_look
from app.services.photo_inbox import waiting_photos
from app.services.profile import PersonOut, member_name, member_out
from app.services.special_days import special_days_now
from app.services.tags import tags_of
from app.services.talk import ReactionOut, reactions_for, talk_counts

router = APIRouter(tags=["feed"])


class FeedEntryOut(BaseModel):
    """What a card shows, and nothing else: no places, events, AI details or drafts."""

    id: uuid.UUID
    diary_id: uuid.UUID | None  # None, like the name, when `tagged`
    diary_name: str | None
    owner: PersonOut
    entry_date: date
    entry_end_date: date | None
    child_age: str | None  # as text; never the birth date, and not when `tagged`
    title: str | None
    body_markdown: str | None
    photo_ids: list[uuid.UUID]
    published_at: datetime
    just_us: bool  # only ever true for someone who can edit the diary
    tagged: bool  # the caller has it by a tag alone, and isn't in the diary
    tagged_names: list[str]  # everyone tagged, as every reader of the entry sees
    reactions: list[ReactionOut]  # row 122
    comment_count: int


class FeedOut(BaseModel):
    entries: list[FeedEntryOut]
    next_cursor: str | None
    as_of: datetime  # send back to POST /feed/seen: later entries stay new
    new_entry_ids: list[uuid.UUID] | None  # the first page only
    # Entry id -> photos added since the person saw it; those entries are in new_entry_ids
    # too. The first page only.
    new_photo_counts: dict[uuid.UUID, int] | None
    has_shared_diaries: bool


class SeenIn(BaseModel):
    up_to: AwareDatetime


class OwnDiaryOut(BaseModel):
    id: uuid.UUID
    name: str


class FeedSummaryOut(BaseModel):
    new_entries: int  # entries with something new: just published, or with new photos
    new_photo_entries: int  # how many of those have only new photos
    new_notices: int  # the number on the bell (row 122)
    waiting_photos: int  # the number on the photo inbox (row 126)
    home: Literal["/feed", "/diaries"]  # where signing in lands
    own_diaries: list[OwnDiaryOut]


def _cursor(news_at: datetime, entry: Entry) -> str:
    return f"{news_at.astimezone(UTC).isoformat()}_{entry.id}"


def _read_cursor(raw: str) -> tuple[datetime, uuid.UUID]:
    at, _, entry_id = raw.partition("_")
    try:
        news_at, parsed_id = datetime.fromisoformat(at), uuid.UUID(entry_id)
        if news_at.tzinfo is None:
            raise ValueError("no time zone")
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid_cursor") from None
    return news_at, parsed_id


async def _has_shared_diaries(db: AsyncSession, user: User) -> bool:
    stmt = (
        select(DiaryPermission.id)
        .join(Diary, Diary.id == DiaryPermission.diary_id)
        .where(
            DiaryPermission.user_id == user.id,
            Diary.owner_user_id != user.id,
            Diary.deleted_at.is_(None),
        )
        .limit(1)
    )
    return (await db.scalar(stmt)) is not None


@router.get("/feed", response_model=FeedOut)
async def get_feed(
    cursor: str | None = None,
    limit: int = Query(FEED_PAGE, ge=1, le=30),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> FeedOut:
    """Latest news first (just published, or photos added since), whatever day each entry is
    about."""
    as_of = datetime.now(UTC)
    places = feed_places(user.id)
    stmt = (
        select(Entry, Diary, User, places.c.at, places.c.tagged)
        .join(places, places.c.id == Entry.id)
        .join(Diary, Diary.id == Entry.diary_id)
        .join(User, User.id == Diary.owner_user_id)
        .options(selectinload(Entry.entry_photos).selectinload(EntryPhoto.photo))
        .order_by(places.c.at.desc(), Entry.id.desc())
        .limit(limit + 1)  # one more says whether there is a next page
    )
    if cursor is not None:
        at, entry_id = _read_cursor(cursor)
        stmt = stmt.where(
            or_(
                places.c.at < at,
                and_(places.c.at == at, Entry.id < entry_id),
            )
        )
    rows = (await db.execute(stmt)).all()
    page = rows[:limit]
    shown = [entry.id for entry, *_ in page]
    reactions = await reactions_for(db, shown, user)
    talk = await talk_counts(db, shown)
    tags = await tags_of(db, shown)
    new_ids = photo_counts = None
    if cursor is None:
        photo_counts = {n.entry_id: n.count for n in await new_photos(db, user.id, as_of)}
        photo_counts |= await new_photos_by_tag(db, user.id, as_of)
        new_ids = [
            *await new_entry_ids(db, user.id, as_of),
            *await new_by_tag(db, user.id, as_of),
            *photo_counts,
        ]
    return FeedOut(
        entries=[
            FeedEntryOut(
                id=entry.id,
                diary_id=None if tagged else entry.diary_id,
                diary_name=None if tagged else diary.name,
                owner=member_out(owner),
                entry_date=entry.entry_date,
                entry_end_date=entry.entry_end_date,
                child_age=None
                if tagged
                else entry_child_age(diary, entry.entry_date, entry.entry_end_date),
                title=entry.title,
                body_markdown=entry.body_markdown,
                photo_ids=shown_photo_ids(entry),
                published_at=entry.published_at,
                just_us=entry.status == JUST_US,
                tagged=tagged,
                tagged_names=[member_name(p) for p in tags[entry.id]],
                reactions=reactions.get(entry.id, []),
                comment_count=talk[entry.id].comments,
            )
            for entry, diary, owner, _, tagged in page
        ],
        next_cursor=_cursor(page[-1][3], page[-1][0]) if len(rows) > limit else None,
        as_of=as_of,
        new_entry_ids=new_ids,
        new_photo_counts=photo_counts,
        has_shared_diaries=await _has_shared_diaries(db, user),
    )


@router.post("/feed/seen", status_code=status.HTTP_204_NO_CONTENT)
async def mark_feed_seen(
    body: SeenIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    """The caller saw the Feed as it was at `up_to` (the first page's `as_of`)."""
    up_to = min(body.up_to, datetime.now(UTC))
    await mark_seen(db, user.id, up_to=up_to)
    await record_feed_look(db, user.id, up_to=up_to)


@router.post("/diaries/{diary_id}/entries/seen", status_code=status.HTTP_204_NO_CONTENT)
async def mark_diary_seen(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    """The caller opened this diary. The page calls this once the diary has loaded, because
    only then is it on screen. A member has seen its entries; its owner, what others said
    about them (row 122)."""
    diary, _ = await _get_diary_or_404(diary_id, user, db)
    now = datetime.now(UTC)
    if diary.owner_user_id == user.id:
        await mark_own_diary_seen(db, diary_id, now)
    else:
        await mark_seen(db, user.id, up_to=now, diary_id=diary_id)
        await record_look(db, user.id, {diary.id: diary.timezone}, now)


@router.post("/diaries/{diary_id}/looked", status_code=status.HTTP_204_NO_CONTENT)
async def mark_diary_looked(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    """The caller has one of this diary's entries on screen. Its other new entries stay new,
    unlike opening the diary. Nothing is kept for the owner."""
    diary, _ = await _get_diary_or_404(diary_id, user, db)
    await record_look(db, user.id, {diary.id: diary.timezone}, datetime.now(UTC))


@router.get("/feed/summary", response_model=FeedSummaryOut)
async def feed_summary(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
    days_now: datetime = Depends(special_days_now),
) -> FeedSummaryOut:
    """What the header and the landing page need, in one small answer."""
    own = (
        await db.execute(
            select(Diary.id, Diary.name)
            .where(Diary.owner_user_id == user.id, Diary.deleted_at.is_(None))
            .order_by(Diary.name, Diary.id)
        )
    ).all()
    now = datetime.now(UTC)
    counts = await new_counts(db, user.id, now)
    with_photos = len(await new_photos(db, user.id, now))
    with_photos += len(await new_photos_by_tag(db, user.id, now))
    by_tag = len(await new_by_tag(db, user.id, now))
    to_feed = not own and (
        await _has_shared_diaries(db, user) or await tagged_in_any(db, user.id)
    )
    return FeedSummaryOut(
        new_entries=sum(counts.values()) + by_tag + with_photos,
        new_photo_entries=with_photos,
        new_notices=await new_notices(db, user, now, days_now),
        waiting_photos=await waiting_photos(db, user.id),
        home="/feed" if to_feed else "/diaries",
        own_diaries=[OwnDiaryOut(id=i, name=n) for i, n in own],
    )
