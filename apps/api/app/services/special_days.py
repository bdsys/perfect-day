"""Suggesting an entry for a special day (row 140): the card on the diary page, its line in
the bell, and what a person turned on, off or skipped.

Suggestions are not stored. Every read works them out from the date in the diary's time zone,
the person's choices and the diary's entries, so one goes by itself once an entry exists.

Who: a diary's owner and its acting editors, who also see every entry in it, drafts and
"Just for us" included (services/entry_access.py). So a day that isn't suggested because an
entry covers it tells them nothing they can't see. Callers check this before they ask.

Private: a choice belongs to one person, and can hint at religion. Never log a day.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Diary, Entry, SpecialDayChoice
from app.services.last_looked import diary_day, diary_zone
from app.services.read_only import is_diary_read_only, read_only_ids_for_owners
from app.services.sharing import managed_diaries
from app.services.special_day_list import Occasion, SpecialDay, occasions_on


def special_days_now() -> datetime:
    """What time it is for the special days: a dependency, so that tests can choose."""
    return datetime.now(UTC)


# ---------------------------------------------------------------------------
# What a person chose
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Choice:
    is_on: bool | None  # None: as the list has it
    skipped_on: date | None


async def choices_of(db: AsyncSession, user_id: uuid.UUID) -> dict[str, Choice]:
    rows = await db.execute(
        select(SpecialDayChoice.day, SpecialDayChoice.is_on, SpecialDayChoice.skipped_on).where(
            SpecialDayChoice.user_id == user_id, SpecialDayChoice.diary_id.is_(None)
        )
    )
    return {day: Choice(is_on, skipped_on) for day, is_on, skipped_on in rows.all()}


def is_on(day: SpecialDay, choices: dict[str, Choice]) -> bool:
    choice = choices.get(day.key)
    return day.starts_on if choice is None or choice.is_on is None else choice.is_on


def _wanted(occasions: Iterable[Occasion], choices: dict[str, Choice]) -> list[Occasion]:
    def skipped(o: Occasion) -> bool:
        choice = choices.get(o.day.key)
        return choice is not None and choice.skipped_on == o.on

    return [o for o in occasions if is_on(o.day, choices) and not skipped(o)]


def _mine(user_id: uuid.UUID, day: SpecialDay) -> tuple:
    return (
        SpecialDayChoice.user_id == user_id,
        SpecialDayChoice.diary_id.is_(None),
        SpecialDayChoice.day == day.key,
    )


async def _save(db: AsyncSession, user_id: uuid.UUID, day: SpecialDay, **values: object) -> None:
    await db.execute(
        insert(SpecialDayChoice)
        .values(id=uuid.uuid4(), user_id=user_id, day=day.key, **values)
        .on_conflict_do_update(constraint="uq_special_day_choices_user_diary_day", set_=values)
    )


async def turn(db: AsyncSession, user_id: uuid.UUID, day: SpecialDay, on: bool) -> None:
    """Suggest *day* from now on, or never again. Turning it on also takes back a skip."""
    if on == day.starts_on:  # what the list says anyway: nothing to remember
        await db.execute(delete(SpecialDayChoice).where(*_mine(user_id, day)))
    else:
        await _save(db, user_id, day, is_on=on, skipped_on=None)
    await db.commit()


async def skip(db: AsyncSession, user_id: uuid.UUID, occasion: Occasion) -> None:
    """ "Not this year": leave this one out, and suggest the next."""
    await _save(db, user_id, occasion.day, skipped_on=occasion.on)
    await db.commit()


async def unskip(db: AsyncSession, user_id: uuid.UUID, day: SpecialDay) -> None:
    mine = _mine(user_id, day)
    await db.execute(delete(SpecialDayChoice).where(*mine, SpecialDayChoice.is_on.is_(None)))
    await db.execute(update(SpecialDayChoice).where(*mine).values(skipped_on=None))
    await db.commit()


# ---------------------------------------------------------------------------
# What is suggested
# ---------------------------------------------------------------------------


async def _covered(
    db: AsyncSession, diary_ids: list[uuid.UUID], days: list[date]
) -> set[tuple[uuid.UUID, date]]:
    """Which of *days* have an entry in which diary: a draft, published or "Just for us", on
    that day or running over it. One in the trash doesn't count."""
    last = func.coalesce(Entry.entry_end_date, Entry.entry_date)
    rows = await db.execute(
        select(Entry.diary_id, Entry.entry_date, last).where(
            Entry.diary_id.in_(diary_ids),
            Entry.deleted_at.is_(None),
            Entry.entry_date <= max(days),
            last >= min(days),
        )
    )
    return {
        (diary_id, day)
        for diary_id, first_day, last_day in rows.all()
        for day in days
        if first_day <= day <= last_day
    }


async def for_diary(
    db: AsyncSession, user_id: uuid.UUID, diary: Diary, now: datetime
) -> list[Occasion]:
    """What the card on this diary's page shows, newest first."""
    occasions = occasions_on(diary_day(diary.timezone, now))
    if not occasions:
        return []
    occasions = _wanted(occasions, await choices_of(db, user_id))
    if not occasions:
        return []
    covered = await _covered(db, [diary.id], [o.on for o in occasions])
    occasions = [o for o in occasions if (diary.id, o.on) not in covered]
    if not occasions or await is_diary_read_only(db, diary):
        return []
    return occasions


@dataclass(frozen=True)
class BellDay:
    """One special day in the bell, for all the person's diaries without an entry for it."""

    occasion: Occasion
    diaries: list[Diary]
    since: datetime  # when the day began
    is_today: bool


async def for_bell(db: AsyncSession, user_id: uuid.UUID, now: datetime) -> list[BellDay]:
    """One line per day, however many diaries. At most four queries."""
    # What day it is anywhere on earth: nearly half the year this ends here, without a query.
    dates = {(now + timedelta(hours=h)).astimezone(UTC).date() for h in (-12, 0, 14)}
    possible = [o for d in dates for o in occasions_on(d)]
    if not possible:
        return []
    choices = await choices_of(db, user_id)
    if not _wanted(possible, choices):
        return []

    managed = await managed_diaries(db, user_id)
    read_only = await read_only_ids_for_owners(db, {d.owner_user_id: tier for d, tier in managed})
    found: dict[Occasion, list[Diary]] = {}
    for diary, _ in managed:
        if diary.id not in read_only:
            for o in _wanted(occasions_on(diary_day(diary.timezone, now)), choices):
                found.setdefault(o, []).append(diary)
    if not found:
        return []
    covered = await _covered(
        db, [d.id for d, _ in managed], sorted({occasion.on for occasion in found})
    )

    lines = []
    for occasion, diaries in found.items():
        waiting = [d for d in diaries if (d.id, occasion.on) not in covered]
        if waiting:
            lines.append(
                BellDay(
                    occasion=occasion,
                    diaries=waiting,
                    since=min(_start_of(occasion.on, d.timezone) for d in waiting),
                    is_today=any(diary_day(d.timezone, now) == occasion.on for d in waiting),
                )
            )
    return lines


def _start_of(day: date, timezone: str) -> datetime:
    return datetime.combine(day, time.min, diary_zone(timezone)).astimezone(UTC)


# ---------------------------------------------------------------------------
# "Add entry"
# ---------------------------------------------------------------------------


async def lock_adding(db: AsyncSession, diary_id: uuid.UUID) -> None:
    """One "Add entry" at a time in a diary, until the transaction ends: of two taps, the
    second finds the first one's entry."""
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('special-day:' || :diary_id))"),
        {"diary_id": str(diary_id)},
    )


async def entry_for(db: AsyncSession, diary_id: uuid.UUID, day: date) -> uuid.UUID | None:
    """The entry that already covers *day*: one of that very day first, then the newest."""
    return await db.scalar(
        select(Entry.id)
        .where(
            Entry.diary_id == diary_id,
            Entry.deleted_at.is_(None),
            Entry.entry_date <= day,
            func.coalesce(Entry.entry_end_date, Entry.entry_date) >= day,
        )
        .order_by((Entry.entry_date == day).desc(), Entry.created_at.desc(), Entry.id)
        .limit(1)
    )
