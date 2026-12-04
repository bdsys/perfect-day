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
from app.models import (
    Diary,
    Entry,
    EntryPhoto,
    Photo,
    PhotoShare,
    PhotoShareItem,
    PublicLink,
    ReceivedPhoto,
    User,
)
from app.services.public_links import active_link, link_token, resolve_link
from app.services.tier import limits_for, tier_limit_error

SHARE_DAYS = 7
MAX_PHOTOS = 20
BOX_MAX = 500  # photos in one account's Shared-with-you box (processing or ready)

ShareState = Literal["open", "opened", "off", "expired"]


class PhotoShareCreate(BaseModel):
    photo_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_PHOTOS)


class ClaimIn(BaseModel):
    token: str = Field(min_length=1, max_length=200)


class ClaimOut(BaseModel):
    received: int
    of: int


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


def queue_shared_photo(received_photo_id: uuid.UUID | str) -> None:
    """Queue the copy job for one received photo; the stuck-row sweep catches any lost."""
    from app.workers.shared_photos import queue_copy

    queue_copy(received_photo_id)


def _inactive() -> HTTPException:
    from app.services.public_links import LINK_INACTIVE

    return HTTPException(status_code=404, detail=LINK_INACTIVE)


def _conflict(code: str) -> HTTPException:
    return HTTPException(status_code=409, detail=code)


async def share_for_link(db: AsyncSession, link: PublicLink, *, lock: bool = False) -> PhotoShare:
    """The share behind a live link (404 `link_inactive` for any other kind)."""
    if link.kind != "photo_share":
        raise _inactive()
    query = select(PhotoShare).where(PhotoShare.id == link.target_id)
    if lock:
        query = query.with_for_update()
    share = (await db.execute(query)).scalar_one_or_none()
    if share is None:
        raise _inactive()
    return share


async def share_live(db: AsyncSession, share: PhotoShare, now: datetime) -> bool:
    """An unclaimed share may still be opened: in its week, entry there, sender still may send."""
    if share.expires_at <= now or share.entry_id is None:
        return False
    entry = (
        await db.execute(
            select(Entry).where(Entry.id == share.entry_id, Entry.deleted_at.is_(None))
        )
    ).scalar_one_or_none()
    if entry is None:
        return False
    return await sender_can_send(db, share)


async def sender_name(db: AsyncSession, share: PhotoShare) -> str | None:
    """Who the link says sent the photos: the sender's display name, else the owner's.

    Never an email address.
    """
    from app.services.wish_lists import shared_by_name

    if share.created_by_user_id is not None:
        sender = await db.get(User, share.created_by_user_id)
        name = ((sender.display_name if sender else None) or "").strip()
        if name:
            return name
    return await shared_by_name(db, share.diary_id)


async def item_count(db: AsyncSession, share: PhotoShare) -> int:
    return (
        await db.execute(
            select(func.count())
            .select_from(PhotoShareItem)
            .where(PhotoShareItem.share_id == share.id)
        )
    ).scalar_one()


async def available_photo_ids(db: AsyncSession, share: PhotoShare) -> list[uuid.UUID]:
    """The ticked photos still on the entry and not deleted, in the order they were ticked."""
    return list(
        (
            await db.execute(
                select(PhotoShareItem.photo_id)
                .join(Photo, Photo.id == PhotoShareItem.photo_id)
                .join(
                    EntryPhoto,
                    (EntryPhoto.photo_id == PhotoShareItem.photo_id)
                    & (EntryPhoto.entry_id == share.entry_id),
                )
                .where(PhotoShareItem.share_id == share.id, Photo.deleted_at.is_(None))
                .order_by(PhotoShareItem.position)
            )
        )
        .scalars()
        .all()
    )


async def box_count(db: AsyncSession, user_id: uuid.UUID) -> int:
    return (
        await db.execute(
            select(func.count())
            .select_from(ReceivedPhoto)
            .where(
                ReceivedPhoto.user_id == user_id,
                ReceivedPhoto.status.in_(("processing", "ready")),
            )
        )
    ).scalar_one()


async def public_share_view(
    db: AsyncSession, token: str, now: datetime
) -> tuple[str | None, int, Literal["open", "opened"]]:
    """What the signed-out page may show: who sent it, how many, and whether it was opened."""
    link, _ = await resolve_link(db, token)
    share = await share_for_link(db, link)
    if share.claimed_at is None and not await share_live(db, share, now):
        raise _inactive()
    state: Literal["open", "opened"] = "opened" if share.claimed_at is not None else "open"
    return await sender_name(db, share), await item_count(db, share), state


async def claim_share(
    db: AsyncSession, token: str, user: User, now: datetime
) -> tuple[int, int, list[uuid.UUID]]:
    """Give the share's photos to *user*: (received, of, received-photo ids).

    The share row is locked, so of two people opening it at once only one gets the
    photos. Refusals leave the link unclaimed, except `already_*`. Does not commit.
    """
    link, _ = await resolve_link(db, token)
    share = await share_for_link(db, link, lock=True)
    if share.claimed_at is not None:
        raise _conflict(
            "already_yours" if share.claimed_by_user_id == user.id else "already_opened"
        )
    if not await share_live(db, share, now):
        raise _inactive()
    if share.created_by_user_id == user.id:
        raise _conflict("own_link")
    photo_ids = await available_photo_ids(db, share)
    of = await item_count(db, share)
    if not photo_ids:
        raise _conflict("nothing_left")
    # Lock the recipient too, so two links opened at once cannot both overfill the box.
    await db.execute(select(User.id).where(User.id == user.id).with_for_update())
    if await box_count(db, user.id) + len(photo_ids) > BOX_MAX:
        raise _conflict("box_full")
    from_name = await sender_name(db, share) or "Someone"
    rows = [
        ReceivedPhoto(
            user_id=user.id,
            share_id=share.id,
            source_photo_id=photo_id,
            from_name=from_name,
            status="processing",
        )
        for photo_id in photo_ids
    ]
    db.add_all(rows)
    share.claimed_by_user_id = user.id
    share.claimed_at = now
    await db.flush()
    return len(rows), of, [row.id for row in rows]


STUCK_AFTER = timedelta(minutes=15)
MAX_COPY_ATTEMPTS = 3


async def sweep_received_photos(db: AsyncSession, now: datetime | None = None) -> dict[str, int]:
    """Re-queue received photos still `processing` after 15 minutes (a lost task or a
    killed worker); after MAX_COPY_ATTEMPTS copies started, mark them `failed`. Commits."""
    now = now or _now()
    requeued = failed = 0
    stuck = (
        await db.execute(
            select(ReceivedPhoto.id, ReceivedPhoto.attempts).where(
                ReceivedPhoto.status == "processing",
                ReceivedPhoto.received_at < now - STUCK_AFTER,
            )
        )
    ).all()
    for rid, attempts in stuck:
        if attempts < MAX_COPY_ATTEMPTS:
            queue_shared_photo(rid)
            requeued += 1
            continue
        row = (
            await db.execute(
                select(ReceivedPhoto).where(ReceivedPhoto.id == rid).with_for_update()
            )
        ).scalar_one_or_none()
        if row is not None and row.status == "processing":
            row.status = "failed"
            failed += 1
        await db.commit()
    return {"requeued": requeued, "failed": failed}
