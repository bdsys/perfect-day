"""On this day (P-1): a diary's published entries from this date in earlier years.

A diary with no entry a year old gets "a month ago today" instead, at most once a week.
Nothing is stored: every read starts from what the person can open right now.
"""

from __future__ import annotations

import uuid
from calendar import isleap
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import ARRAY, ColumnElement, Date, Select, and_, exists, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased, selectinload

from app.models import Diary, DiaryPermission, Entry, EntryPhoto, Photo
from app.services.entry_access import PUBLISHED
from app.services.feed import feed_conditions

YEARS_BACK = 100
MAX_SHOWN = 30

Kind = Literal["years", "month"]


@dataclass(frozen=True)
class Memory:
    entry: Entry
    diary_name: str
    years_ago: int  # 0 for "a month ago"


def this_day_in_earlier_years(today: date) -> list[date]:
    """This date in each earlier year, closest first. In a year without a 29 February its
    entries come up on the 28th, with the 28th's own."""
    days: list[date] = []
    for year in range(today.year - 1, today.year - 1 - YEARS_BACK, -1):
        if (today.month, today.day) == (2, 28) and isleap(year) and not isleap(today.year):
            days.append(date(year, 2, 29))
        if (today.month, today.day) != (2, 29) or isleap(year):
            days.append(today.replace(year=year))
    return days


def year_before(today: date) -> date:
    if (today.month, today.day) == (2, 29):
        return date(today.year - 1, 2, 28)
    return today.replace(year=today.year - 1)


def month_before(today: date) -> date | None:
    """The same day number in the month before; None when that month has no such day."""
    last = today.replace(day=1) - timedelta(days=1)
    return last.replace(day=today.day) if today.day <= last.day else None


def _today(tz_name: str, now: datetime) -> date:
    try:
        return now.astimezone(ZoneInfo(tz_name)).date()
    except (ZoneInfoNotFoundError, ValueError):
        return now.astimezone(UTC).date()


def _on_or_across(days: Sequence[date]) -> ColumnElement[bool]:
    """The entry is about one of *days*, or runs over it."""
    day = func.unnest(literal(list(days), ARRAY(Date))).column_valued("day")
    across = exists(select(day).where(day.between(Entry.entry_date, Entry.entry_end_date)))
    return or_(Entry.entry_date.in_(days), and_(Entry.entry_end_date.is_not(None), across))


def _has_photo(entry_id: InstrumentedAttribute[uuid.UUID]) -> ColumnElement[bool]:
    return exists(
        select(EntryPhoto.photo_id)
        .join(Photo, Photo.id == EntryPhoto.photo_id)
        .where(EntryPhoto.entry_id == entry_id, Photo.deleted_at.is_(None))
    )


def _a_month_ago(today: date) -> ColumnElement[bool] | None:
    """What keeps "a month ago today" rare: the diary has nothing a year old, and the entry
    is the first with a photo in its week (Monday to Sunday)."""
    day = month_before(today)
    if day is None:
        return None
    other = aliased(Entry)
    published = (
        other.diary_id == Entry.diary_id,
        other.status == PUBLISHED,
        other.deleted_at.is_(None),
    )
    return and_(
        Entry.entry_date == day,
        _has_photo(Entry.id),
        ~exists(select(other.id).where(*published, other.entry_date <= year_before(today))),
        ~exists(
            select(other.id).where(
                *published,
                other.entry_date >= day - timedelta(days=day.weekday()),
                other.entry_date < day,
                _has_photo(other.id),
            )
        ),
    )


async def _find(
    db: AsyncSession, readable: Select[tuple[Entry, str]], today_of: Mapping[uuid.UUID, date]
) -> tuple[Kind, list[Memory]]:
    """*readable* selects what the person may see here; *today_of* is each diary's own day."""
    diaries_on: dict[date, list[uuid.UUID]] = defaultdict(list)
    for diary_id, today in today_of.items():
        diaries_on[today].append(diary_id)
    # At most three different days at once, whatever the time zones.
    earlier = {today: this_day_in_earlier_years(today) for today in diaries_on}

    async def matching(rules: list[ColumnElement[bool]]) -> list[tuple[Entry, str]]:
        if not rules:
            return []
        stmt = (
            readable.where(or_(*rules))
            .options(selectinload(Entry.entry_photos).selectinload(EntryPhoto.photo))
            .order_by(Entry.entry_date.desc(), Entry.published_at.desc(), Entry.id.desc())
            .limit(MAX_SHOWN)
        )
        return [(entry, name) for entry, name in (await db.execute(stmt)).all()]

    rows = await matching(
        [
            and_(Entry.diary_id.in_(ids), _on_or_across(earlier[today]))
            for today, ids in diaries_on.items()
        ]
    )
    if rows:
        memories = []
        for entry, name in rows:
            today = today_of[entry.diary_id]
            end = entry.entry_end_date or entry.entry_date
            closest = next(d for d in earlier[today] if entry.entry_date <= d <= end)
            memories.append(Memory(entry, name, today.year - closest.year))
        # Stable: within a year, the query's order stays.
        return "years", sorted(memories, key=lambda m: m.years_ago)

    month_rules = [
        and_(Entry.diary_id.in_(ids), rule)
        for today, ids in diaries_on.items()
        if (rule := _a_month_ago(today)) is not None
    ]
    found = [Memory(entry, name, 0) for entry, name in await matching(month_rules)]
    return ("month" if found else "years"), found


async def for_feed(
    db: AsyncSession, user_id: uuid.UUID, now: datetime
) -> tuple[Kind, list[Memory]]:
    """From the diaries other people share with the person: the Feed's own rule. An entry
    that is just for us doesn't come back by itself, on an editor's Feed either."""
    zones = await db.execute(
        select(Diary.id, Diary.timezone)
        .join(DiaryPermission, DiaryPermission.diary_id == Diary.id)
        .where(
            DiaryPermission.user_id == user_id,
            Diary.owner_user_id != user_id,
            Diary.deleted_at.is_(None),
        )
    )
    readable = (
        select(Entry, Diary.name)
        .join(Diary, Diary.id == Entry.diary_id)
        .join(DiaryPermission, DiaryPermission.diary_id == Diary.id)
        .where(*feed_conditions(user_id), Entry.status == PUBLISHED)
    )
    return await _find(db, readable, {diary_id: _today(tz, now) for diary_id, tz in zones.all()})


async def for_diary(db: AsyncSession, diary: Diary, now: datetime) -> tuple[Kind, list[Memory]]:
    """From one diary the caller has been let into. Published entries only, for its owner too."""
    readable = (
        select(Entry, Diary.name)
        .join(Diary, Diary.id == Entry.diary_id)
        .where(
            Entry.diary_id == diary.id,
            Entry.status == PUBLISHED,
            Entry.deleted_at.is_(None),
        )
    )
    return await _find(db, readable, {diary.id: _today(diary.timezone, now)})
