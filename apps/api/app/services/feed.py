"""The Feed (row 121): published entries of the diaries other people share with a person.

Nothing is copied per person. Every read joins through the person's own
`diary_permissions` rows, so removing someone takes effect on their next read.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, Select, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Diary, DiaryPermission, Entry

# Someone new, or back after a while, gets this much as new, never the whole history.
NEW_WINDOW = timedelta(days=7)


def feed_conditions(user_id: uuid.UUID) -> list[ColumnElement[bool]]:
    """What is in a person's Feed, for a select from Entry joined to Diary and DiaryPermission."""
    return [
        DiaryPermission.user_id == user_id,
        Diary.owner_user_id != user_id,
        Diary.deleted_at.is_(None),
        Entry.status == "published",
        Entry.deleted_at.is_(None),
        Entry.published_at.is_not(None),
    ]


def shown_photo_ids(entry: Entry) -> list[uuid.UUID]:
    """The entry's photos in their order, without deleted ones. Needs `entry_photos` and each
    one's `photo` loaded."""
    return [
        ep.photo_id
        for ep in sorted(entry.entry_photos, key=lambda ep: (ep.position is None, ep.position or 0))
        if ep.photo is not None and ep.photo.deleted_at is None
    ]


def _new_entries(stmt: Select, user_id: uuid.UUID, now: datetime) -> Select:
    """Narrow *stmt* (a select over Entry) to the entries that are new to the person."""
    return (
        stmt.select_from(Entry)
        .join(Diary, Diary.id == Entry.diary_id)
        .join(DiaryPermission, DiaryPermission.diary_id == Diary.id)
        .where(
            *feed_conditions(user_id),
            Entry.published_at > now - NEW_WINDOW,
            or_(
                DiaryPermission.entries_seen_at.is_(None),
                Entry.published_at > DiaryPermission.entries_seen_at,
            ),
            # An editor's own entry isn't news to them. NULL-safe: most rows name nobody.
            Entry.published_by_user_id.is_distinct_from(user_id),
            Entry.created_by_user_id.is_distinct_from(user_id),
        )
    )


def new_entries(stmt: Select, user_id: uuid.UUID, now: datetime) -> Select:
    """The Feed's rule for what is new to a person, for others that count with it (the
    weekly round-up, row 127). Joins Diary and DiaryPermission, so callers may narrow
    further on either."""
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


async def mark_seen(
    db: AsyncSession,
    user_id: uuid.UUID,
    *,
    up_to: datetime,
    diary_id: uuid.UUID | None = None,
) -> None:
    """The person has seen everything published up to *up_to*: in one diary, or in all of
    them. Never moves the time back, so a late request can't make seen entries new."""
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
    await db.execute(stmt)
    await db.commit()
