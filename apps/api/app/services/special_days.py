"""Suggesting an entry for a special day (row 140): the card on the diary page, its line in
the bell, and what a person turned on, off or skipped.

Suggestions are not stored. Every read works them out from the date in the diary's time zone,
the person's choices and the diary's entries, so one goes by itself once an entry exists.

Who: a diary's owner and its acting editors, who also see every entry in it, drafts and
"Just for us" included (services/entry_access.py). So a day that isn't suggested because an
entry covers it tells them nothing they can't see. Callers check this before they ask.

A holiday is chosen per person, the child's own days per person and diary: with two children
in two diaries, each has their own birthday to turn off.

Private: a choice belongs to one person, and can hint at religion. Never log a day.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time

from sqlalchemy import ColumnElement, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Diary, Entry, SpecialDayChoice
from app.services.last_looked import diary_day, diary_zone
from app.services.read_only import is_diary_read_only, read_only_ids_for_owners
from app.services.sharing import managed_diaries
from app.services.special_day_list import ChildsDay, Occasion, SpecialDay, occasions_on
from app.services.special_days_child import HALF_BIRTHDAY, MONTHS, childs_occasions

Day = SpecialDay | ChildsDay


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


# By diary and day: the diary for the child's own days, None for a holiday.
Choices = dict[tuple[uuid.UUID | None, str], Choice]


async def choices_of(
    db: AsyncSession, user_id: uuid.UUID, diary_ids: Collection[uuid.UUID] = ()
) -> Choices:
    """The person's holidays, and the child's days of *diary_ids*."""
    c = SpecialDayChoice
    rows = await db.execute(
        select(c.diary_id, c.day, c.is_on, c.skipped_on).where(
            c.user_id == user_id, or_(c.diary_id.is_(None), c.diary_id.in_(diary_ids))
        )
    )
    return {(diary, day): Choice(on, skipped_on) for diary, day, on, skipped_on in rows.all()}


def is_on(day: Day, choices: Choices, diary_id: uuid.UUID | None = None) -> bool:
    choice = choices.get((diary_id, day.key))
    return day.starts_on if choice is None or choice.is_on is None else choice.is_on


def _wanted(occasions: Iterable[Occasion], choices: Choices) -> list[Occasion]:
    def skipped(o: Occasion) -> bool:
        choice = choices.get((o.diary_id, o.day.key))
        return choice is not None and choice.skipped_on == o.on

    on = [o for o in occasions if is_on(o.day, choices, o.diary_id)]
    # At six months with both on, it is one day and not two: "6 months old".
    months = {(o.diary_id, o.on) for o in on if o.day == MONTHS}
    return [
        o
        for o in on
        if not skipped(o) and not (o.day == HALF_BIRTHDAY and (o.diary_id, o.on) in months)
    ]


def _mine(user_id: uuid.UUID, day: Day, diary_id: uuid.UUID | None) -> tuple:
    return (
        SpecialDayChoice.user_id == user_id,
        SpecialDayChoice.diary_id.is_(None)
        if diary_id is None
        else SpecialDayChoice.diary_id == diary_id,
        SpecialDayChoice.day == day.key,
    )


async def _save(
    db: AsyncSession, user_id: uuid.UUID, day: Day, diary_id: uuid.UUID | None, **values: object
) -> None:
    await db.execute(
        insert(SpecialDayChoice)
        .values(id=uuid.uuid4(), user_id=user_id, diary_id=diary_id, day=day.key, **values)
        .on_conflict_do_update(constraint="uq_special_day_choices_user_diary_day", set_=values)
    )


async def turn(
    db: AsyncSession, user_id: uuid.UUID, day: Day, on: bool, diary_id: uuid.UUID | None = None
) -> None:
    """Suggest *day* from now on, or never again. Turning it on also takes back a skip."""
    if on == day.starts_on:  # what the list says anyway: nothing to remember
        await db.execute(delete(SpecialDayChoice).where(*_mine(user_id, day, diary_id)))
    else:
        await _save(db, user_id, day, diary_id, is_on=on, skipped_on=None)
    await db.commit()


async def skip(db: AsyncSession, user_id: uuid.UUID, occasion: Occasion) -> None:
    """ "Not this year": leave this one out, and suggest the next."""
    await _save(db, user_id, occasion.day, occasion.diary_id, skipped_on=occasion.on)
    await db.commit()


async def _take_back_skips(db: AsyncSession, *which: ColumnElement[bool]) -> None:
    await db.execute(delete(SpecialDayChoice).where(*which, SpecialDayChoice.is_on.is_(None)))
    await db.execute(update(SpecialDayChoice).where(*which).values(skipped_on=None))


async def unskip(
    db: AsyncSession, user_id: uuid.UUID, day: Day, diary_id: uuid.UUID | None = None
) -> None:
    await _take_back_skips(db, *_mine(user_id, day, diary_id))
    await db.commit()


async def forget_skipped_birthdays(db: AsyncSession, diary_id: uuid.UUID) -> None:
    """The diary's birth date was changed or removed. A skipped birthday holds its day and
    month, so it goes too, for everybody. What is on or off stays. Doesn't commit."""
    await _take_back_skips(db, SpecialDayChoice.diary_id == diary_id)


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


def offered(diary: Diary, now: datetime) -> list[Occasion]:
    """Every day that may be offered in *diary* now, whatever anybody chose, newest first;
    on one date the child's own day before a holiday."""
    today = diary_day(diary.timezone, now)
    return sorted(
        [*childs_occasions(diary, today), *occasions_on(today)], key=lambda o: o.on, reverse=True
    )


async def for_diary(
    db: AsyncSession, user_id: uuid.UUID, diary: Diary, now: datetime
) -> list[Occasion]:
    """What the card on this diary's page shows, newest first."""
    occasions = offered(diary, now)
    if not occasions:
        return []
    occasions = _wanted(occasions, await choices_of(db, user_id, [diary.id]))
    if not occasions:
        return []
    covered = await _covered(db, [diary.id], [o.on for o in occasions])
    occasions = [o for o in occasions if (diary.id, o.on) not in covered]
    if not occasions or await is_diary_read_only(db, diary):
        return []
    return occasions


@dataclass(frozen=True)
class BellDay:
    """One special day in the bell, for all the person's diaries without an entry for it. A
    child's own day is that child's diary's alone."""

    occasion: Occasion
    diaries: list[Diary]
    since: datetime  # when the day began
    is_today: bool


async def for_bell(db: AsyncSession, user_id: uuid.UUID, now: datetime) -> list[BellDay]:
    """One line per day, however many diaries. At most four queries, and most days one."""
    managed = await managed_diaries(db, user_id)
    days = [(diary, offered(diary, now)) for diary, _ in managed]
    if not any(occasions for _, occasions in days):
        return []
    choices = await choices_of(db, user_id, [d.id for d, _ in managed])
    days = [(diary, _wanted(occasions, choices)) for diary, occasions in days]
    if not any(occasions for _, occasions in days):
        return []

    read_only = await read_only_ids_for_owners(db, {d.owner_user_id: tier for d, tier in managed})
    found: dict[Occasion, list[Diary]] = {}
    for diary, occasions in days:
        if diary.id not in read_only:
            for o in occasions:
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
