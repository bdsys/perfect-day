"""Special days (row 140): the card on a diary's page, Profile → Special days, and the child's
own days in a diary's settings.

A day's key is only ever in a request or response body. Addresses end up in logs, and a day
can hint at a family's religion.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.core.text import InputModel
from app.models import Diary, User
from app.routers.v1.diaries import _get_diary_or_404
from app.routers.v1.entries import EntryCreate, new_handmade_entry
from app.services.child_age import childs_birth_date
from app.services.entry_access import may_edit
from app.services.last_looked import diary_day
from app.services.sharing import managed_diaries
from app.services.special_day_list import (
    DAYS,
    GROUPS,
    ChildsDay,
    Occasion,
    SpecialDay,
    next_date,
)
from app.services.special_days import (
    choices_of,
    entry_for,
    for_diary,
    is_on,
    lock_adding,
    offered,
    skip,
    special_days_now,
    turn,
    unskip,
)
from app.services.special_days_child import CHILDS_DAYS, MONTHS, days_to_choose

router = APIRouter(tags=["special days"])


class SuggestionOut(BaseModel):
    day: str
    name: str
    date: date
    childs: bool  # the child's own day: chosen in this diary's settings, not in Profile
    monthly: bool  # the next one is a month away, not a year


class SuggestionsOut(BaseModel):
    days: list[SuggestionOut]  # newest first


class DayIn(InputModel):
    day: str


class EntryRefOut(BaseModel):
    entry_id: uuid.UUID


class ChildsDayOut(BaseModel):
    day: str
    name: str
    on: bool


class ChildsDaysOut(BaseModel):
    days: list[ChildsDayOut]


class ListedDayOut(BaseModel):
    day: str
    name: str
    next_date: date | None
    on: bool


class ListedGroupOut(BaseModel):
    name: str
    days: list[ListedDayOut]


class DiaryRefOut(BaseModel):
    id: uuid.UUID
    name: str


class SpecialDaysOut(BaseModel):
    groups: list[ListedGroupOut]
    # Those with a child's birthday to choose about, in each one's settings.
    diaries: list[DiaryRefOut]


class DiaryDayIn(DayIn):
    diary_id: uuid.UUID | None = None  # for the child's own days, and only for them


class TurnIn(DiaryDayIn):
    on: bool


class SkipIn(DiaryDayIn):
    date: date  # which one: the date on the card
    skipped: bool  # False: undo


def _day_or_404(key: str) -> SpecialDay | ChildsDay:
    day = DAYS.get(key) or CHILDS_DAYS.get(key)
    if day is None:
        raise HTTPException(status_code=404, detail="not_found")
    return day


async def _editable_diary_or_404(diary_id: uuid.UUID, user: User, db: AsyncSession) -> Diary:
    """Owner and acting editors only; a viewer gets the 404 a stranger gets."""
    diary, role = await _get_diary_or_404(diary_id, user, db)
    if not may_edit(role):
        raise HTTPException(status_code=404, detail="not_found")
    return diary


async def _whose_or_404(
    day: SpecialDay | ChildsDay, diary_id: uuid.UUID | None, user: User, db: AsyncSession
) -> Diary | None:
    """The diary for a child's own day, None for a holiday, which has no diary."""
    if (diary_id is not None) != isinstance(day, ChildsDay):
        raise HTTPException(status_code=404, detail="not_found")
    return None if diary_id is None else await _editable_diary_or_404(diary_id, user, db)


@router.get("/diaries/{diary_id}/special-days", response_model=SuggestionsOut)
async def suggested_days(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
    now: datetime = Depends(special_days_now),
) -> SuggestionsOut:
    diary = await _editable_diary_or_404(diary_id, user, db)
    return SuggestionsOut(
        days=[
            SuggestionOut(
                day=o.day.key,
                name=o.title,
                date=o.on,
                childs=o.diary_id is not None,
                monthly=o.day == MONTHS,
            )
            for o in await for_diary(db, user.id, diary, now)
        ]
    )


@router.post("/diaries/{diary_id}/special-days/entry", response_model=EntryRefOut)
async def add_entry(
    diary_id: uuid.UUID,
    body: DayIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
    now: datetime = Depends(special_days_now),
) -> EntryRefOut:
    """An ordinary handmade draft for the day, or the entry that already covers it: a second
    tap, or a repeat after a lost answer, opens the first one's draft."""
    diary = await _editable_diary_or_404(diary_id, user, db)
    day = _day_or_404(body.day)
    found = next((o for o in offered(diary, now) if o.day == day), None)
    if found is None:  # the page lay open past the last day, or the birth date was changed
        raise HTTPException(status_code=409, detail="day_is_over")
    await lock_adding(db, diary_id)  # held until new_handmade_entry commits
    entry_id = await entry_for(db, diary_id, found.on)
    if entry_id is None:
        made = await new_handmade_entry(
            diary_id,
            EntryCreate(entry_date=found.on, title=found.title),
            user,
            db,
            title_kept_from_ai=isinstance(day, ChildsDay),
        )
        entry_id = made.id
    return EntryRefOut(entry_id=entry_id)


@router.get("/diaries/{diary_id}/special-days/childs", response_model=ChildsDaysOut)
async def list_childs_days(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
    now: datetime = Depends(special_days_now),
) -> ChildsDaysOut:
    """The boxes in the diary's settings, with the caller's own choices. No dates: only the
    owner is sent the birth date. The owner gets the boxes before there is one, to show as
    soon as it is typed; an editor only once there is something to choose about."""
    diary = await _editable_diary_or_404(diary_id, user, db)
    if diary.owner_user_id != user.id and childs_birth_date(diary) is None:
        return ChildsDaysOut(days=[])
    choices = await choices_of(db, user.id, [diary_id])
    return ChildsDaysOut(
        days=[
            ChildsDayOut(day=day.key, name=day.name, on=is_on(day, choices, diary_id))
            for day in days_to_choose(diary, diary_day(diary.timezone, now))
        ]
    )


@router.get("/special-days", response_model=SpecialDaysOut)
async def list_days(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
    now: datetime = Depends(special_days_now),
) -> SpecialDaysOut:
    """The whole list, with the caller's own choices."""
    choices = await choices_of(db, user.id)
    diaries = [d for d, _ in await managed_diaries(db, user.id) if childs_birth_date(d)]
    today = (now - timedelta(hours=12)).date()  # the last place on earth where it is still today
    return SpecialDaysOut(
        groups=[
            ListedGroupOut(
                name=group.name,
                days=[
                    ListedDayOut(
                        day=day.key,
                        name=day.name,
                        next_date=next_date(day, today),
                        on=is_on(day, choices),
                    )
                    for day in group.days
                ],
            )
            for group in GROUPS
        ],
        diaries=[
            DiaryRefOut(id=d.id, name=d.name) for d in sorted(diaries, key=lambda d: d.created_at)
        ],
    )


@router.put("/special-days/choice", status_code=status.HTTP_204_NO_CONTENT)
async def turn_day(
    body: TurnIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    """A tick in a list; "Don't suggest again" on the card, and its Undo."""
    day = _day_or_404(body.day)
    await _whose_or_404(day, body.diary_id, user, db)
    await turn(db, user.id, day, body.on, body.diary_id)


@router.put("/special-days/skip", status_code=status.HTTP_204_NO_CONTENT)
async def skip_day(
    body: SkipIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
    now: datetime = Depends(special_days_now),
) -> None:
    """ "Not this year" on the card, and its Undo."""
    day = _day_or_404(body.day)
    diary = await _whose_or_404(day, body.diary_id, user, db)
    if isinstance(day, SpecialDay) and body.date not in day.dates(body.date.year):
        raise HTTPException(status_code=404, detail="not_found")
    if not body.skipped:
        await unskip(db, user.id, day, body.diary_id)
        return
    occasion = Occasion(day, body.date, day.name, body.diary_id)
    # Only the one on the card: any other answer would let an editor guess at the birth date.
    if diary is not None and not any(
        o.day == day and o.on == body.date for o in offered(diary, now)
    ):
        raise HTTPException(status_code=409, detail="day_is_over")
    await skip(db, user.id, occasion)
