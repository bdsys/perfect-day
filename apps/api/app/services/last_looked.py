"""When each person last looked at a diary, for its owner's Sharing page (Plus and Family).

Only the latest day is kept, and only one coarse word leaves the server.
`entries_seen_at` can't serve: the Feed moves it for every shared diary at once, and
opening a single entry doesn't move it (services/feed.py).
Design: docs/superpowers/specs/2026-12-22-last-looked-design.md
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, tzinfo
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Diary, DiaryPermission, Entry
from app.services.feed import FEED_PAGE, feed_conditions, last_news_at

# Migration 0066 gave this day to everyone already in a diary: looks from before the feature
# existed don't count, and "not yet" beside someone who reads the diary would be wrong. So
# nothing is said about them until they look again.
BEFORE_COUNTING = date.min

LastLooked = Literal["today", "this_week", "this_month", "before_this_month", "not_yet"]


def diary_zone(timezone: str) -> tzinfo:
    """The diary's time zone; UTC if its name isn't known here."""
    try:
        return ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return UTC


def diary_day(timezone: str, now: datetime) -> date:
    """The day it is at *now* in the diary's time zone."""
    return now.astimezone(diary_zone(timezone)).date()


def last_looked_label(looked_on: date | None, today: date) -> LastLooked | None:
    if looked_on == BEFORE_COUNTING:
        return None
    if looked_on is None:
        return "not_yet"
    days_ago = (today - looked_on).days
    if days_ago <= 0:
        return "today"
    if days_ago < 7:
        return "this_week"
    if (looked_on.year, looked_on.month) == (today.year, today.month):
        return "this_month"
    return "before_this_month"


async def record_look(
    db: AsyncSession, user_id: uuid.UUID, diaries: dict[uuid.UUID, str], now: datetime
) -> None:
    """The person looked at these diaries (id to time zone) today. Writes once a day at
    most, never moves the day back, and does nothing for someone who isn't a member."""
    for diary_id, timezone in sorted(diaries.items()):  # one lock order for all requests
        today = diary_day(timezone, now)
        await db.execute(
            update(DiaryPermission)
            .where(
                DiaryPermission.user_id == user_id,
                DiaryPermission.diary_id == diary_id,
                or_(
                    DiaryPermission.last_looked_on.is_(None),
                    DiaryPermission.last_looked_on < today,
                ),
            )
            .values(last_looked_on=today)
            .execution_options(synchronize_session=False)
        )


async def record_feed_look(db: AsyncSession, user_id: uuid.UUID, *, up_to: datetime) -> None:
    """The person saw the Feed's first page as it was at *up_to*: the diaries with an entry
    on it, not every diary shared with them."""
    news_at = last_news_at()  # the Feed's own order
    page = (
        select(Entry.diary_id)
        .join(Diary, Diary.id == Entry.diary_id)
        .join(DiaryPermission, DiaryPermission.diary_id == Diary.id)
        .where(*feed_conditions(user_id), news_at <= up_to)
        .order_by(news_at.desc(), Entry.id.desc())
        .limit(FEED_PAGE)
        .subquery()
    )
    rows = await db.execute(
        select(Diary.id, Diary.timezone).where(Diary.id.in_(select(page.c.diary_id)))
    )
    await record_look(db, user_id, {i: tz for i, tz in rows.all()}, up_to)
