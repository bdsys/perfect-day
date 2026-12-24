"""Finding an entry of a diary again (backlog P-7, P-5): for everyone in the diary."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, date, datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends
from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.core.text import InputModel
from app.models import User
from app.routers.v1.diaries import _get_diary_or_404
from app.services.find_entries import (
    SEARCH_MAX_CHARS,
    entries_in_month,
    findable,
    months_with_entries,
    search_entries,
    search_words,
    snippet,
)

router = APIRouter(prefix="/diaries/{diary_id}/entries", tags=["entries"])


def _is_a_month(value: str) -> str:
    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", value) or value.startswith("0000"):
        raise ValueError("a month looks like 2026-03")
    return value


class FoundEntry(BaseModel):
    """Just enough to show an entry and open it."""

    id: uuid.UUID
    title: str | None
    entry_date: date
    entry_end_date: date | None
    status: Literal["draft", "published", "just_us"]  # always published for a viewer

    model_config = ConfigDict(from_attributes=True)


class MonthOut(BaseModel):
    month: str
    first_month: str | None  # of the entries the caller may see; None when there are none
    last_month: str | None
    months: list[str]  # every month an entry starts in, oldest first
    entries: list[FoundEntry]


def _month(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


@router.get("/month", response_model=MonthOut)
async def get_month(
    diary_id: uuid.UUID,
    month: Annotated[str, AfterValidator(_is_a_month)] | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> MonthOut:
    """The entries that cover any day of a month. Without `month`: the newest month an entry
    starts in, or this month in an empty diary."""
    diary, role = await _get_diary_or_404(diary_id, user, db)
    visible = findable(diary_id, role)
    months, last_day = await months_with_entries(db, visible)
    if month is not None:
        first_day = date(int(month[:4]), int(month[5:]), 1)
    elif months:
        first_day = months[-1]
    else:
        first_day = datetime.now(UTC).astimezone(ZoneInfo(diary.timezone)).date().replace(day=1)
    entries = await entries_in_month(db, visible, first_day)
    return MonthOut(
        month=_month(first_day),
        first_month=_month(months[0]) if months else None,
        last_month=_month(last_day) if last_day else None,
        months=[_month(m) for m in months],
        entries=[FoundEntry.model_validate(e) for e in entries],
    )


def _has_words(value: str) -> str:
    if not search_words(value):
        raise ValueError("nothing to look for")
    return value


class SearchIn(InputModel):
    q: Annotated[str, StringConstraints(max_length=SEARCH_MAX_CHARS), AfterValidator(_has_words)]


class SearchHit(FoundEntry):
    snippet: str  # the words around the first match


class SearchOut(BaseModel):
    entries: list[SearchHit]
    more: bool  # there are older ones that aren't listed


@router.post("/search", response_model=SearchOut)
async def search(
    diary_id: uuid.UUID,
    body: SearchIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> SearchOut:
    """Entries with every word in their title or text, newest day first.

    A POST that changes nothing: the words are private, and an address, query string
    included, is written to the access logs. Never log them here either."""
    _, role = await _get_diary_or_404(diary_id, user, db)
    words = search_words(body.q)
    entries, more = await search_entries(db, findable(diary_id, role), words)
    return SearchOut(
        entries=[
            SearchHit(
                **FoundEntry.model_validate(e).model_dump(),
                snippet=snippet(e.body_markdown, words),
            )
            for e in entries
        ],
        more=more,
    )
