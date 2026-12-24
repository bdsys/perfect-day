"""Which Google calendars a diary reads (row 76).

``diary_calendar_filters`` has a row for each calendar the owner has chosen, now or before.
With no rows the diary reads the owner's main calendar and nothing else; once there are rows,
only those that are on. A calendar nobody ticked is never read. Of one that is unticked, only
the events that are on an entry stay (Andrew, 2026-12-24).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import ColumnElement, delete, exists, select, update

from app.models import Diary, DiaryCalendarFilter, Event, ScanJob

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.services.google_calendars import GoogleCalendar

# Google's own name for a person's main calendar, whichever account is connected.
MAIN_CALENDAR = "primary"
# Each is at least one request to Google at every scan.
MAX_CALENDARS = 10
# Off and on again within this is a slip of the thumb: its events are read anew, but no rule
# gets another turn at those it had passed over.
SHORT_BREAK = timedelta(days=1)


class UnknownCalendar(Exception):  # noqa: N818 — reads as the outcome
    """The owner's Google account doesn't list this calendar."""


def _turned_off() -> ColumnElement[bool]:
    return exists().where(
        DiaryCalendarFilter.diary_id == Event.diary_id,
        DiaryCalendarFilter.google_calendar_id == Event.calendar_id,
        DiaryCalendarFilter.enabled.is_(False),
    )


def turned_on() -> ColumnElement[bool]:
    """The event's calendar has not been turned off.

    One that a scan was just storing when its calendar was turned off can be left until the
    next scan (forget_turned_off). It must not become an entry, be offered for one, or be
    counted.
    """
    return ~_turned_off()


async def is_turned_off(db: AsyncSession, diary_id: uuid.UUID, calendar_id: str) -> bool:
    found = await db.scalar(
        select(DiaryCalendarFilter.id).where(
            DiaryCalendarFilter.diary_id == diary_id,
            DiaryCalendarFilter.google_calendar_id == calendar_id,
            DiaryCalendarFilter.enabled.is_(False),
        )
    )
    return found is not None


async def forget_turned_off(db: AsyncSession, diary_id: uuid.UUID) -> None:
    """Delete the events of calendars that are off, but for those on an entry.

    Any entry keeps its events: a draft, and one in the trash, which can be restored. A copy
    in a calendar that is on is an event of its own, and stays.
    """
    await db.execute(
        delete(Event)
        .where(
            Event.diary_id == diary_id,
            Event.source == "google_calendar",
            Event.entry_id.is_(None),
            _turned_off(),
        )
        .execution_options(synchronize_session=False)
    )


async def chosen_rows(db: AsyncSession, diary_id: uuid.UUID) -> list[DiaryCalendarFilter]:
    """Every calendar the owner has chosen for the diary, on or off: the main one first."""
    rows = await db.execute(
        select(DiaryCalendarFilter)
        .where(DiaryCalendarFilter.diary_id == diary_id)
        .order_by(
            DiaryCalendarFilter.google_calendar_id != MAIN_CALENDAR,
            DiaryCalendarFilter.created_at,
            DiaryCalendarFilter.google_calendar_id,
        )
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars())


async def save_choice(
    db: AsyncSession, diary: Diary, wanted: set[str], listed: dict[str, GoogleCalendar]
) -> bool:
    """Read exactly *wanted* from now on. True when that turns a calendar on.

    One turned off is forgotten (forget_turned_off), its sync token too: Google would only
    tell what changed since, and turning it on again must read all of it.

    *listed* is what the owner's Google account has now, by id. A calendar it no longer has
    can stay on, but not be turned on. Raises UnknownCalendar. Does not commit; the caller
    holds the diary's row, so two saves can't interleave.
    """
    now = datetime.now(tz=UTC)
    rows = {row.google_calendar_id: row for row in await chosen_rows(db, diary.id)}
    on = {id_ for id_, row in rows.items() if row.enabled} if rows else {MAIN_CALENDAR}
    if wanted - on - listed.keys() - {MAIN_CALENDAR}:  # the main one may be hidden in Google
        raise UnknownCalendar
    if wanted == on:
        return False

    if not rows:
        # Until now it read the main calendar without a row: that carries on as it was.
        job = (
            await db.execute(select(ScanJob).where(ScanJob.diary_id == diary.id))
        ).scalar_one_or_none()
        # Its events show it was read too: migration 0058 cleared the tokens.
        read = job is not None and (
            job.last_calendar_cursor is not None
            or await db.scalar(
                select(
                    exists().where(
                        Event.diary_id == diary.id,
                        Event.source == "google_calendar",
                        Event.calendar_id == MAIN_CALENDAR,
                    )
                )
            )
        )
        rows[MAIN_CALENDAR] = DiaryCalendarFilter(
            diary_id=diary.id,
            google_calendar_id=MAIN_CALENDAR,
            enabled=True,
            choose_past=not read,
            last_read_at=job.last_scan_completed_at if job is not None and read else None,
        )
        db.add(rows[MAIN_CALENDAR])
        await db.flush()  # first in the order chosen

    for id_ in on - wanted:
        rows[id_].enabled = False
        rows[id_].problem = None
        rows[id_].sync_token = None
        if id_ == MAIN_CALENDAR:
            await db.execute(
                update(ScanJob)
                .where(ScanJob.diary_id == diary.id)
                .values(last_calendar_cursor=None)
            )
    for id_ in sorted(wanted - on):
        row = rows.get(id_)
        if row is None:
            row = DiaryCalendarFilter(diary_id=diary.id, google_calendar_id=id_, choose_past=True)
            db.add(row)
            rows[id_] = row
        elif row.last_read_at is None or now - row.last_read_at > SHORT_BREAK:
            row.choose_past = True
        elif not row.choose_past:
            # Its events come back as new ones. Those over by the last read had their turn.
            row.past_until = max(row.past_until or row.last_read_at, row.last_read_at)
        row.enabled = True
    for id_, row in rows.items():
        if id_ in listed and id_ != MAIN_CALENDAR:
            row.name = listed[id_].name
    await db.flush()
    await forget_turned_off(db, diary.id)
    return bool(wanted - on)
