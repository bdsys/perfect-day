"""Special days (row 140): the card on a diary's page, and Profile → Special days.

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
from app.routers.v1.entries import EntryCreate, create_entry
from app.services.entry_access import may_edit
from app.services.last_looked import diary_day
from app.services.special_day_list import (
    DAYS,
    GROUPS,
    Occasion,
    SpecialDay,
    next_date,
    occasions_on,
)
from app.services.special_days import (
    choices_of,
    entry_for,
    for_diary,
    is_on,
    lock_adding,
    skip,
    special_days_now,
    turn,
    unskip,
)

router = APIRouter(tags=["special days"])


class SuggestionOut(BaseModel):
    day: str
    name: str
    date: date


class SuggestionsOut(BaseModel):
    days: list[SuggestionOut]  # newest first


class DayIn(InputModel):
    day: str


class EntryRefOut(BaseModel):
    entry_id: uuid.UUID


class ListedDayOut(BaseModel):
    day: str
    name: str
    next_date: date | None
    on: bool


class ListedGroupOut(BaseModel):
    name: str
    days: list[ListedDayOut]


class SpecialDaysOut(BaseModel):
    groups: list[ListedGroupOut]


class TurnIn(DayIn):
    on: bool


class SkipIn(DayIn):
    date: date  # which one: the date on the card
    skipped: bool  # False: undo


def _day_or_404(key: str) -> SpecialDay:
    day = DAYS.get(key)
    if day is None:
        raise HTTPException(status_code=404, detail="not_found")
    return day


async def _editable_diary_or_404(diary_id: uuid.UUID, user: User, db: AsyncSession) -> Diary:
    """Owner and acting editors only; a viewer gets the 404 a stranger gets."""
    diary, role = await _get_diary_or_404(diary_id, user, db)
    if not may_edit(role):
        raise HTTPException(status_code=404, detail="not_found")
    return diary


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
            SuggestionOut(day=o.day.key, name=o.day.name, date=o.on)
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
    on = next((o.on for o in occasions_on(diary_day(diary.timezone, now)) if o.day == day), None)
    if on is None:  # the page lay open past the last day
        raise HTTPException(status_code=409, detail="day_is_over")
    await lock_adding(db, diary_id)  # held until create_entry commits
    entry_id = await entry_for(db, diary_id, on)
    if entry_id is None:
        made = await create_entry(diary_id, EntryCreate(entry_date=on, title=day.name), user, db)
        entry_id = made.id
    return EntryRefOut(entry_id=entry_id)


@router.get("/special-days", response_model=SpecialDaysOut)
async def list_days(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
    now: datetime = Depends(special_days_now),
) -> SpecialDaysOut:
    """The whole list, with the caller's own choices."""
    choices = await choices_of(db, user.id)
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
        ]
    )


@router.put("/special-days/choice", status_code=status.HTTP_204_NO_CONTENT)
async def turn_day(
    body: TurnIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    """A tick in the list; "Don't suggest again" on the card, and its Undo."""
    await turn(db, user.id, _day_or_404(body.day), body.on)


@router.put("/special-days/skip", status_code=status.HTTP_204_NO_CONTENT)
async def skip_day(
    body: SkipIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    """ "Not this year" on the card, and its Undo."""
    day = _day_or_404(body.day)
    if body.date not in day.dates(body.date.year):
        raise HTTPException(status_code=404, detail="not_found")
    if body.skipped:
        await skip(db, user.id, Occasion(day, body.date))
    else:
        await unskip(db, user.id, day)
