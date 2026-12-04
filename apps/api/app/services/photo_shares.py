"""Send photos to another parent (tracker row 72).

A share is up to 20 photos of one entry behind a `public_links` row of kind `photo_share`.
The link works for a week and for one person: the first account to open it gets its own
copy of the photos, in their "Shared with you" box. Functions here do not commit; routers do.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import deletion_state
from app.models import Diary, Entry, EntryPhoto, Photo, PhotoShare, PublicLink, User
from app.services.public_links import active_link, link_token
from app.services.tier import limits_for, tier_limit_error

SHARE_DAYS = 7
MAX_PHOTOS = 20

ShareState = Literal["open", "opened", "off", "expired"]


class PhotoShareCreate(BaseModel):
    photo_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_PHOTOS)


class PhotoShareOut(BaseModel):
    id: uuid.UUID
    url_token: str | None
    photo_count: int
    expires_at: datetime
    state: ShareState
    opened_by_name: str | None
    opened_at: datetime | None


def _now() -> datetime:
    return datetime.now(tz=UTC)


async def check_photos_on_entry(db: AsyncSession, entry: Entry, photo_ids: list[uuid.UUID]) -> None:
    """422 unless every photo is distinct, on this entry, and not deleted."""
    if len(set(photo_ids)) != len(photo_ids):
        raise HTTPException(status_code=422, detail="duplicate_photo")
    found = (
        await db.execute(
            select(func.count())
            .select_from(EntryPhoto)
            .join(Photo, Photo.id == EntryPhoto.photo_id)
            .where(
                EntryPhoto.entry_id == entry.id,
                EntryPhoto.photo_id.in_(photo_ids),
                Photo.deleted_at.is_(None),
            )
        )
    ).scalar_one()
    if found != len(photo_ids):
        raise HTTPException(status_code=422, detail="photo_not_on_entry")


async def ensure_photo_share_allowed(db: AsyncSession, diary: Diary, now: datetime) -> None:
    """403 `tier_limit` when the owner's plan has no unopened share link left.

    Counts the owner's links, across their diaries, that are not turned off, not
    opened and not past their week. The owner's row is locked first, so two sends
    cannot both take the last slot.
    """
    owner = (
        await db.execute(select(User).where(User.id == diary.owner_user_id).with_for_update())
    ).scalar_one()
    limit = limits_for(owner.subscription_tier).open_photo_shares
    used = (
        await db.execute(
            select(func.count())
            .select_from(PhotoShare)
            .join(Diary, Diary.id == PhotoShare.diary_id)
            .join(
                PublicLink,
                (PublicLink.kind == "photo_share") & (PublicLink.target_id == PhotoShare.id),
            )
            .where(
                Diary.owner_user_id == owner.id,
                Diary.deleted_at.is_(None),
                PublicLink.revoked_at.is_(None),
                PhotoShare.claimed_at.is_(None),
                PhotoShare.expires_at > now,
            )
        )
    ).scalar_one()
    if used >= limit:
        raise tier_limit_error(source="photo_share", limit=limit, current=used, needed=used + 1)


def new_share(entry: Entry, user: User, now: datetime) -> PhotoShare:
    return PhotoShare(
        diary_id=entry.diary_id,
        entry_id=entry.id,
        created_by_user_id=user.id,
        expires_at=now + timedelta(days=SHARE_DAYS),
    )


async def sender_can_send(db: AsyncSession, share: PhotoShare) -> bool:
    """Whether the person who made the link may still hand its photos over.

    Their account is active, and they are the diary's owner or an editor who still acts
    as one (an editor whose owner left Family acts as a viewer).
    """
    from app.routers.v1.diaries import _get_diary_or_404

    if share.created_by_user_id is None:
        return False
    sender = await db.get(User, share.created_by_user_id)
    if sender is None or deletion_state(sender) != "active":
        return False
    try:
        _, role = await _get_diary_or_404(share.diary_id, sender, db)
    except HTTPException:
        return False
    return role != "viewer"


async def share_state(db: AsyncSession, share: PhotoShare, now: datetime) -> ShareState:
    if share.claimed_at is not None:
        return "opened"
    link = await active_link(db, kind="photo_share", target_id=share.id)
    if link is None:
        return "off"
    if share.expires_at <= now:
        return "expired"
    return "open"


async def photo_share_out(db: AsyncSession, share: PhotoShare, now: datetime) -> PhotoShareOut:
    from app.models import PhotoShareItem

    state = await share_state(db, share, now)
    token = None
    if state == "open":
        link = await active_link(db, kind="photo_share", target_id=share.id)
        token = link_token(link) if link is not None else None
    count = (
        await db.execute(
            select(func.count())
            .select_from(PhotoShareItem)
            .where(PhotoShareItem.share_id == share.id)
        )
    ).scalar_one()
    opened_by = None
    if share.claimed_by_user_id is not None:
        claimer = await db.get(User, share.claimed_by_user_id)
        # The display name only: never the email address.
        opened_by = claimer.display_name if claimer is not None else None
    return PhotoShareOut(
        id=share.id,
        url_token=token,
        photo_count=count,
        expires_at=share.expires_at,
        state=state,
        opened_by_name=opened_by,
        opened_at=share.claimed_at,
    )
