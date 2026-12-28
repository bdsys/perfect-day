"""The bell in the header (row 122)."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, status
from pydantic import AwareDatetime, BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models import User
from app.services.bell import NoticeOut, mark_bell_seen, notices
from app.services.special_days import special_days_now

router = APIRouter(prefix="/bell", tags=["bell"])


class BellOut(BaseModel):
    notices: list[NoticeOut]
    as_of: datetime  # send back to POST /bell/seen: later notices stay new


class BellSeenIn(BaseModel):
    up_to: AwareDatetime


@router.get("", response_model=BellOut)
async def get_bell(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
    days_now: datetime = Depends(special_days_now),
) -> BellOut:
    as_of = datetime.now(UTC)
    return BellOut(notices=await notices(db, user, as_of, days_now), as_of=as_of)


@router.post("/seen", status_code=status.HTTP_204_NO_CONTENT)
async def bell_seen(
    body: BellSeenIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    await mark_bell_seen(db, user, up_to=min(body.up_to, datetime.now(UTC)))
