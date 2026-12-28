"""The Feed (row 121): published entries of the diaries other people share with a person.
An editor's Feed also has the entries that are just for the owner and editors. And the
entries a person is tagged in without being in the diary (row 148).

Nothing is copied per person. Every read joins through the person's own
`diary_permissions` or `entry_tags` rows, so removing someone takes effect on their next read.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import (
    ColumnElement,
    Select,
    Subquery,
    and_,
    exists,
    false,
    func,
    not_,
    or_,
    select,
    true,
    union_all,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Diary, DiaryPermission, Entry, EntryPhoto, EntryTag, Photo
from app.services.entry_access import finished_for, tagged_in
from app.services.photo_order import photos_in_order

# Someone new, or back after a while, gets this much as new, never the whole history.
NEW_WINDOW = timedelta(days=7)

# How many entries the Feed's first page holds.
FEED_PAGE = 10


def feed_conditions(user_id: uuid.UUID) -> list[ColumnElement[bool]]:
    """What is in a person's Feed, for a select from Entry joined to Diary and DiaryPermission."""
    return [
        DiaryPermission.user_id == user_id,
        Diary.owner_user_id != user_id,
        Diary.deleted_at.is_(None),
        finished_for(user_id),
        Entry.deleted_at.is_(None),
        Entry.published_at.is_not(None),
    ]


def shown_photo_ids(entry: Entry) -> list[uuid.UUID]:
    """The entry's photos in the one order (services/photo_order.py), without deleted ones.
    Needs `entry_photos` and each one's `photo` loaded."""
    return [p.id for p in photos_in_order(entry)]


def _newly_published(user_id: uuid.UUID, now: datetime) -> ColumnElement[bool]:
    """The entry itself is new to the person: published lately, since they last looked."""
    return and_(
        Entry.published_at > now - NEW_WINDOW,
        or_(
            DiaryPermission.entries_seen_at.is_(None),
            Entry.published_at > DiaryPermission.entries_seen_at,
        ),
        # An editor's own entry isn't news to them. NULL-safe: most rows name nobody.
        Entry.published_by_user_id.is_distinct_from(user_id),
        Entry.created_by_user_id.is_distinct_from(user_id),
    )


def last_news_at() -> ColumnElement[datetime]:
    """When an entry last had news: a photo added since it was published, else its publishing.
    The Feed's order, so an old entry with new photos is where the person can see them."""
    added = (
        select(func.max(EntryPhoto.added_at))
        .join(Photo, Photo.id == EntryPhoto.photo_id)
        .where(
            EntryPhoto.entry_id == Entry.id,
            EntryPhoto.added_at > Entry.published_at,
            Photo.deleted_at.is_(None),
        )
        .correlate(Entry)
        .scalar_subquery()
    )
    return func.coalesce(added, Entry.published_at)


def opened_at() -> ColumnElement[datetime]:
    """When a tag opened the entry: the later of the tag and the publishing. Needs EntryTag."""
    return func.greatest(EntryTag.created_at, Entry.published_at)


def _tagged_outside(stmt: Select, user_id: uuid.UUID) -> Select:
    """Narrow *stmt* (a select over Entry) to those *user_id* has by a tag alone: not theirs,
    and not in a diary they are in, where the entry is already."""
    in_it = exists().where(
        DiaryPermission.diary_id == Entry.diary_id, DiaryPermission.user_id == user_id
    )
    return (
        stmt.join(Diary, Diary.id == Entry.diary_id)
        .join(EntryTag, and_(EntryTag.entry_id == Entry.id, EntryTag.user_id == user_id))
        .where(
            tagged_in(user_id),
            Diary.owner_user_id != user_id,
            Diary.deleted_at.is_(None),
            Entry.deleted_at.is_(None),
            Entry.published_at.is_not(None),
            ~in_it,
        )
    )


def feed_places(user_id: uuid.UUID) -> Subquery:
    """Every entry in a person's Feed, once: `id`, `diary_id`, `at` (its place, latest first)
    and `tagged` (theirs by a tag alone). One they are tagged in is placed by when it was
    opened to them, or by its news since."""
    shared = (
        select(Entry.id, Entry.diary_id, last_news_at().label("at"), false().label("tagged"))
        .join(Diary, Diary.id == Entry.diary_id)
        .join(DiaryPermission, DiaryPermission.diary_id == Diary.id)
        .where(*feed_conditions(user_id))
    )
    at = func.greatest(EntryTag.created_at, last_news_at()).label("at")
    tagged = _tagged_outside(select(Entry.id, Entry.diary_id, at, true().label("tagged")), user_id)
    return union_all(shared, tagged).subquery("feed_places")


async def tagged_in_any(db: AsyncSession, user_id: uuid.UUID) -> bool:
    """A tag opens at least one entry to them, whose diary they aren't in."""
    found = await db.scalar(_tagged_outside(select(Entry.id), user_id).limit(1))
    return found is not None


def _newly_opened(now: datetime) -> ColumnElement[bool]:
    return and_(
        opened_at() > now - NEW_WINDOW,
        or_(EntryTag.seen_at.is_(None), opened_at() > EntryTag.seen_at),
    )


async def new_by_tag(db: AsyncSession, user_id: uuid.UUID, now: datetime) -> list[uuid.UUID]:
    """The entries lately opened to the person by a tag alone, that they haven't seen."""
    stmt = _tagged_outside(select(Entry.id), user_id).where(_newly_opened(now))
    return list(await db.scalars(stmt.order_by(opened_at().desc(), Entry.id.desc())))


async def new_photos_by_tag(
    db: AsyncSession, user_id: uuid.UUID, now: datetime
) -> dict[uuid.UUID, int]:
    """`new_photos` for the entries a person has by a tag alone: how many, by entry."""
    stmt = (
        _tagged_outside(select(Entry.id, func.count()), user_id)
        .join(EntryPhoto, EntryPhoto.entry_id == Entry.id)
        .join(Photo, Photo.id == EntryPhoto.photo_id)
        .where(
            not_(_newly_opened(now)),
            Photo.deleted_at.is_(None),
            EntryPhoto.added_at > opened_at(),
            EntryPhoto.added_at > now - NEW_WINDOW,
            or_(EntryTag.seen_at.is_(None), EntryPhoto.added_at > EntryTag.seen_at),
        )
        .group_by(Entry.id)
    )
    return {entry_id: n for entry_id, n in await db.execute(stmt)}


def _new_entries(stmt: Select, user_id: uuid.UUID, now: datetime) -> Select:
    """Narrow *stmt* (a select over Entry) to the entries that are new to the person."""
    return (
        stmt.select_from(Entry)
        .join(Diary, Diary.id == Entry.diary_id)
        .join(DiaryPermission, DiaryPermission.diary_id == Diary.id)
        .where(*feed_conditions(user_id), _newly_published(user_id, now))
    )


def new_entries(stmt: Select, user_id: uuid.UUID, now: datetime) -> Select:
    """The Feed's rule for which entries are new to a person, for others that count with it
    (the weekly round-up, row 127). Joins Diary and DiaryPermission, so callers may narrow
    further on either. Photos added later are left out on purpose: the round-up counts only
    entries the person hasn't seen (Andrew, 2026-12-20). See new_photos for those."""
    return _new_entries(stmt, user_id, now)


async def new_entry_ids(db: AsyncSession, user_id: uuid.UUID, now: datetime) -> list[uuid.UUID]:
    """The entries that are new to the person, newest first."""
    stmt = _new_entries(select(Entry.id), user_id, now)
    stmt = stmt.order_by(Entry.published_at.desc(), Entry.id.desc())
    return list((await db.scalars(stmt)).all())


async def new_counts(db: AsyncSession, user_id: uuid.UUID, now: datetime) -> dict[uuid.UUID, int]:
    """How many entries are new to the person, per diary. Diaries with none are left out."""
    stmt = _new_entries(select(Entry.diary_id, func.count()), user_id, now)
    rows = await db.execute(stmt.group_by(Entry.diary_id))
    return {diary_id: n for diary_id, n in rows.all()}


@dataclass(frozen=True)
class NewPhotos:
    """Photos added to one entry that the person has not seen: one piece of news, however
    many photos and however they were added."""

    entry_id: uuid.UUID
    diary_id: uuid.UUID
    count: int


async def new_photos(db: AsyncSession, user_id: uuid.UUID, now: datetime) -> list[NewPhotos]:
    """Published entries with photos added since the person last looked, in the last 7 days,
    by someone else. An entry that is itself new to them is left out: all of it is new."""
    stmt = (
        select(Entry.id, Entry.diary_id, func.count())
        .select_from(EntryPhoto)
        .join(Photo, Photo.id == EntryPhoto.photo_id)
        .join(Entry, Entry.id == EntryPhoto.entry_id)
        .join(Diary, Diary.id == Entry.diary_id)
        .join(DiaryPermission, DiaryPermission.diary_id == Diary.id)
        .where(
            *feed_conditions(user_id),
            not_(_newly_published(user_id, now)),
            Photo.deleted_at.is_(None),
            # Not the photos it was published with, nor any from before this was recorded.
            EntryPhoto.added_at > Entry.published_at,
            EntryPhoto.added_at > now - NEW_WINDOW,
            or_(
                DiaryPermission.entries_seen_at.is_(None),
                EntryPhoto.added_at > DiaryPermission.entries_seen_at,
            ),
            EntryPhoto.added_by_user_id.is_distinct_from(user_id),
        )
        .group_by(Entry.id, Entry.diary_id)
    )
    return [NewPhotos(entry_id, diary_id, n) for entry_id, diary_id, n in await db.execute(stmt)]


async def mark_seen(
    db: AsyncSession,
    user_id: uuid.UUID,
    *,
    up_to: datetime,
    diary_id: uuid.UUID | None = None,
) -> None:
    """The person has seen everything published or added up to *up_to*: in one diary, or in all of
    them and in the entries they are tagged in. Never moves the time back, so a late request
    can't make seen entries new."""
    stmt = (
        update(DiaryPermission)
        .where(
            DiaryPermission.user_id == user_id,
            or_(
                DiaryPermission.entries_seen_at.is_(None),
                DiaryPermission.entries_seen_at < up_to,
            ),
        )
        .values(entries_seen_at=up_to)
        .execution_options(synchronize_session=False)
    )
    if diary_id is not None:
        stmt = stmt.where(DiaryPermission.diary_id == diary_id)
    else:
        await db.execute(
            update(EntryTag)
            .where(
                EntryTag.user_id == user_id,
                or_(EntryTag.seen_at.is_(None), EntryTag.seen_at < up_to),
            )
            .values(seen_at=up_to)
            .execution_options(synchronize_session=False)
        )
    await db.execute(stmt)
    await db.commit()
