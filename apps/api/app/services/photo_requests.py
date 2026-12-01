"""Photo requests ("Ask for photos"): a link-only page where people send photos for one day.

The link lives a week. Functions here do not commit; routers do.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Diary, PhotoRequest, PublicLink, User
from app.services.public_links import active_link, link_token
from app.services.tier import limits_for, tier_limit_error
from app.services.wish_lists import LinkOut

PHOTO_REQUEST_DAYS = 7


class PhotoRequestCreate(BaseModel):
    day: date


class PhotoRequestOut(BaseModel):
    id: uuid.UUID
    day: date
    expires_at: datetime
    link: LinkOut


def request_live(req: PhotoRequest, now: datetime | None = None) -> bool:
    """True until the week ends. The link's own state is checked by the caller."""
    return (now or datetime.now(tz=UTC)) < req.expires_at


def check_day(day: date, diary_tz: str, now: datetime | None = None) -> None:
    """422 `invalid_day` for a day after the diary's local today. Any past day is fine."""
    now = now or datetime.now(tz=UTC)
    if day > now.astimezone(ZoneInfo(diary_tz)).date():
        raise HTTPException(status_code=422, detail="invalid_day")


def new_request(diary: Diary, day: date, user: User, now: datetime | None = None) -> PhotoRequest:
    now = now or datetime.now(tz=UTC)
    return PhotoRequest(
        diary_id=diary.id,
        day=day,
        created_by_user_id=user.id,
        expires_at=now + timedelta(days=PHOTO_REQUEST_DAYS),
    )


async def ensure_photo_request_allowed(
    db: AsyncSession, diary: Diary, now: datetime | None = None
) -> None:
    """Raise 403 `tier_limit` when the diary owner's plan has no open request left.

    Counts requests in the owner's diaries whose link is not revoked and whose week
    has not ended, so turning one off or letting it end frees its slot. Whoever
    creates it, the owner's plan decides. The owner's row is locked first, so two
    creates cannot both take the last slot.
    """
    now = now or datetime.now(tz=UTC)
    owner = (
        await db.execute(select(User).where(User.id == diary.owner_user_id).with_for_update())
    ).scalar_one()
    limit = limits_for(owner.subscription_tier).open_photo_requests
    used = (
        await db.execute(
            select(func.count())
            .select_from(PhotoRequest)
            .join(Diary, Diary.id == PhotoRequest.diary_id)
            .join(
                PublicLink,
                (PublicLink.kind == "photo_request") & (PublicLink.target_id == PhotoRequest.id),
            )
            .where(
                Diary.owner_user_id == owner.id,
                Diary.deleted_at.is_(None),
                PublicLink.revoked_at.is_(None),
                PhotoRequest.expires_at > now,
            )
        )
    ).scalar_one()
    if used >= limit:
        raise tier_limit_error(source="photo_request", limit=limit, current=used, needed=used + 1)


async def load_request(db: AsyncSession, request_id: uuid.UUID) -> PhotoRequest:
    req = (
        await db.execute(select(PhotoRequest).where(PhotoRequest.id == request_id))
    ).scalar_one_or_none()
    if req is None:
        raise HTTPException(status_code=404, detail="not_found")
    return req


async def photo_request_out(db: AsyncSession, req: PhotoRequest) -> PhotoRequestOut:
    link = await active_link(db, kind="photo_request", target_id=req.id)
    if link is None:  # callers only serialize requests they just made or listed as live
        raise HTTPException(status_code=404, detail="not_found")
    token = link_token(link)
    return PhotoRequestOut(
        id=req.id,
        day=req.day,
        expires_at=req.expires_at,
        link=LinkOut(token=token, path=f"/p/{token}"),
    )
