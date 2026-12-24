"""On this day (P-1): the card on the Feed and on the owner's diary page."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models import User
from app.routers.v1.diaries import _get_diary_or_404
from app.services.feed import shown_photo_ids
from app.services.on_this_day import Kind, Memory, for_diary, for_feed

router = APIRouter(tags=["on this day"])


class MemoryOut(BaseModel):
    """One row of the card, and nothing else: no story, place, events or AI details."""

    id: uuid.UUID
    diary_id: uuid.UUID
    diary_name: str
    entry_date: date
    entry_end_date: date | None
    title: str | None
    photo_id: uuid.UUID | None
    years_ago: int  # 0 when kind is "month"


class OnThisDayOut(BaseModel):
    kind: Kind  # "month": a month ago today, for a diary with nothing a year old
    memories: list[MemoryOut]


def _now() -> datetime:
    return datetime.now(UTC)


def _out(found: tuple[Kind, list[Memory]]) -> OnThisDayOut:
    kind, memories = found
    return OnThisDayOut(
        kind=kind,
        memories=[
            MemoryOut(
                id=m.entry.id,
                diary_id=m.entry.diary_id,
                diary_name=m.diary_name,
                entry_date=m.entry.entry_date,
                entry_end_date=m.entry.entry_end_date,
                title=m.entry.title,
                photo_id=next(iter(shown_photo_ids(m.entry)), None),
                years_ago=m.years_ago,
            )
            for m in memories
        ],
    )


@router.get("/feed/on-this-day", response_model=OnThisDayOut)
async def feed_on_this_day(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> OnThisDayOut:
    """From the diaries other people share with the caller."""
    return _out(await for_feed(db, user.id, _now()))


@router.get("/diaries/{diary_id}/on-this-day", response_model=OnThisDayOut)
async def diary_on_this_day(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> OnThisDayOut:
    diary, _ = await _get_diary_or_404(diary_id, user, db)
    return _out(await for_diary(db, diary, _now()))
