"""Send photos to another parent (tracker row 72).

A share is up to 20 photos of one entry behind a `public_links` row of kind `photo_share`.
The link works for a week and for one person: the first account to open it gets its own
copy of the photos, in their "Shared with you" box. Functions here do not commit; routers do.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import deletion_state
from app.core.text import InputModel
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
from app.services.deletion_records import GOES_WITH_IT
from app.services.entry_access import JUST_US
from app.services.friends import pick_friend
from app.services.public_links import active_link, link_token, resolve_link
from app.services.storage import ensure_storage_room
from app.services.tier import limits_for, tier_limit_error

SHARE_DAYS = 7
MAX_PHOTOS = 20
BOX_MAX = 500  # photos in one account's Shared-with-you box (processing or ready)

# "sent": to a friend by name (row 147), so there was never a link.
ShareState = Literal["open", "opened", "sent", "off", "expired"]


class PhotoShareCreate(BaseModel):
    photo_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_PHOTOS)
    friend_id: uuid.UUID | None = None  # straight to them, instead of a link


class ClaimIn(InputModel):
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
            # A link whose entry is gone, or just for us now, can't be opened (or reached to
            # turn off): no slot.
            .join(Entry, Entry.id == PhotoShare.entry_id)
            .join(
                PublicLink,
                (PublicLink.kind == "photo_share") & (PublicLink.target_id == PhotoShare.id),
            )
            .where(
                Diary.owner_user_id == owner.id,
                Diary.deleted_at.is_(None),
                Entry.deleted_at.is_(None),
                Entry.status != JUST_US,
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


def add_items(db: AsyncSession, share: PhotoShare, photo_ids: list[uuid.UUID]) -> None:
    db.add_all(
        PhotoShareItem(share_id=share.id, position=i, photo_id=photo_id)
        for i, photo_id in enumerate(photo_ids)
    )


async def sender_can_send(db: AsyncSession, share: PhotoShare) -> bool:
    """Whether the person who made the link may still hand its photos over.

    Their account is active, and they are the diary's owner or an editor who still acts
    as one (an editor whose owner left Family acts as a viewer).
    """
    from app.routers.v1.diaries import _get_diary_or_404

    if share.created_by_user_id is None or share.diary_id is None:
        return False  # a share of no diary never had a link
    sender = await db.get(User, share.created_by_user_id)
    if sender is None or deletion_state(sender) != "active":
        return False
    try:
        _, role = await _get_diary_or_404(share.diary_id, sender, db)
    except HTTPException:
        return False
    return role != "viewer"


def sent_by_name() -> ColumnElement[bool]:
    """For a query on PhotoShare: it went to a friend, without a link."""
    return ~exists().where(
        PublicLink.kind == "photo_share", PublicLink.target_id == PhotoShare.id
    ).correlate(PhotoShare)


async def share_state(db: AsyncSession, share: PhotoShare, now: datetime) -> ShareState:
    if share.claimed_at is not None:
        by_name = select(PhotoShare.id).where(PhotoShare.id == share.id, sent_by_name())
        return "sent" if await db.scalar(by_name) is not None else "opened"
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
    """An unclaimed share may still be opened: in its week, entry there and not just for us,
    sender still may send."""
    if share.expires_at <= now or share.entry_id is None:
        return False
    entry = (
        await db.execute(
            select(Entry).where(
                Entry.id == share.entry_id, Entry.deleted_at.is_(None), Entry.status != JUST_US
            )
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
    return await shared_by_name(db, share.diary_id) if share.diary_id is not None else None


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
                select(Photo.id)
                .join(PhotoShareItem, PhotoShareItem.photo_id == Photo.id)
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
    if share.claimed_at is not None:
        # Once opened, a forwarded link tells nobody who sent what.
        return None, 0, "opened"
    return await sender_name(db, share), await item_count(db, share), "open"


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
    return len(photo_ids), of, await _hand_over(db, share, photo_ids, user, now)


async def send_to_friend(
    db: AsyncSession,
    entry: Entry,
    photo_ids: list[uuid.UUID],
    sender: User,
    friend_id: uuid.UUID,
    now: datetime,
) -> tuple[PhotoShare, list[uuid.UUID]]:
    """The photos, straight into a friend's box: (share, received-photo ids). Those of this
    entry that are in the box already aren't sent twice: the earlier share when that is all of
    them. The caller has checked the entry and that the photos are on it. Does not commit."""
    friend = await pick_friend(db, sender, friend_id)
    await _lock_recipient(db, friend)
    there = {
        photo_id: share_id
        for photo_id, share_id in await db.execute(
            select(ReceivedPhoto.source_photo_id, ReceivedPhoto.share_id)
            .join(PhotoShare, PhotoShare.id == ReceivedPhoto.share_id)
            .where(
                ReceivedPhoto.user_id == friend.id,
                ReceivedPhoto.source_photo_id.in_(photo_ids),
                ReceivedPhoto.status.in_(("processing", "ready")),
                PhotoShare.entry_id == entry.id,
            )
            .order_by(PhotoShare.claimed_at)
        )
    }
    new = [photo_id for photo_id in photo_ids if photo_id not in there]
    if not new:
        return await db.get_one(PhotoShare, there[photo_ids[0]]), []
    share = new_share(entry, sender, now)
    db.add(share)
    await db.flush()
    add_items(db, share, new)
    return share, await _hand_to_friend(db, share, new, friend, now)


async def send_from_library(
    db: AsyncSession, photo_ids: list[uuid.UUID], sender: User, friend_id: uuid.UUID, now: datetime
) -> list[uuid.UUID]:
    """The sender's own photos, straight into a friend's box: the received-photo ids. One that
    is in the box already isn't sent twice. The caller has checked that they are the sender's
    and holds them. Does not commit."""
    friend = await pick_friend(db, sender, friend_id)
    await _lock_recipient(db, friend)
    there = set(
        await db.scalars(
            select(ReceivedPhoto.source_photo_id).where(
                ReceivedPhoto.user_id == friend.id,
                ReceivedPhoto.source_photo_id.in_(photo_ids),
                ReceivedPhoto.status.in_(("processing", "ready")),
            )
        )
    )
    new = [photo_id for photo_id in photo_ids if photo_id not in there]
    if not new:
        return []
    share = PhotoShare(created_by_user_id=sender.id, expires_at=now + timedelta(days=SHARE_DAYS))
    db.add(share)
    await db.flush()
    add_items(db, share, new)
    return await _hand_to_friend(db, share, new, friend, now)


async def _hand_to_friend(
    db: AsyncSession, share: PhotoShare, photo_ids: list[uuid.UUID], friend: User, now: datetime
) -> list[uuid.UUID]:
    try:
        return await _hand_over(db, share, photo_ids, friend, now)
    except HTTPException:
        # Their box or their plan's storage. Which one, and what plan, is theirs to know.
        raise _conflict("friend_box_full") from None


async def _lock_recipient(db: AsyncSession, user: User) -> None:
    """So two links opened at once cannot both overfill the box. Not FOR UPDATE: a share *they*
    are sending at this moment holds their row by its foreign key, and two friends sending to
    each other would wait for one another."""
    await db.execute(select(User.id).where(User.id == user.id).with_for_update(key_share=True))


async def _hand_over(
    db: AsyncSession, share: PhotoShare, photo_ids: list[uuid.UUID], user: User, now: datetime
) -> list[uuid.UUID]:
    """Put the photos in *user*'s box, to be copied: the received-photo ids. Refused as a whole
    when there is no room."""
    await _lock_recipient(db, user)
    if await box_count(db, user.id) + len(photo_ids) > BOX_MAX:
        raise _conflict("box_full")
    # Room for these photos, and for those of another link still being copied.
    arriving = select(ReceivedPhoto.source_photo_id).where(
        ReceivedPhoto.user_id == user.id, ReceivedPhoto.status == "processing"
    )
    incoming = (
        await db.execute(
            select(func.coalesce(func.sum(Photo.bytes), 0)).where(
                or_(Photo.id.in_(photo_ids), Photo.id.in_(arriving))
            )
        )
    ).scalar_one()
    await ensure_storage_room(db, user, int(incoming))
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
    return [row.id for row in rows]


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
            await db.execute(select(ReceivedPhoto).where(ReceivedPhoto.id == rid).with_for_update())
        ).scalar_one_or_none()
        if row is not None and row.status == "processing":
            row.status = "failed"
            failed += 1
        await db.commit()
    return {"requeued": requeued, "failed": failed}


# ---------------------------------------------------------------------------
# Shared with you: the recipient's box
# ---------------------------------------------------------------------------


class ReceivedPhotoOut(BaseModel):
    id: uuid.UUID
    status: Literal["processing", "ready", "failed"]
    from_name: str
    received_at: datetime
    photo_id: uuid.UUID | None
    taken_at: datetime | None


async def list_received(db: AsyncSession, user: User) -> list[ReceivedPhotoOut]:
    rows = (
        await db.execute(
            select(ReceivedPhoto, Photo.taken_at)
            .outerjoin(Photo, Photo.id == ReceivedPhoto.photo_id)
            # At most one item per photo (check_photos_on_entry), so no row comes twice.
            .outerjoin(
                PhotoShareItem,
                (PhotoShareItem.share_id == ReceivedPhoto.share_id)
                & (PhotoShareItem.photo_id == ReceivedPhoto.source_photo_id),
            )
            .where(ReceivedPhoto.user_id == user.id)
            # Photos sent together arrive at the same moment: keep the order they were sent in.
            .order_by(
                ReceivedPhoto.received_at.desc(),
                PhotoShareItem.position.nulls_last(),
                Photo.taken_at.nulls_last(),
                ReceivedPhoto.id,
            )
        )
    ).all()
    return [
        ReceivedPhotoOut(
            id=row.id,
            status=row.status,
            from_name=row.from_name,
            received_at=row.received_at,
            photo_id=row.photo_id,
            taken_at=taken_at,
        )
        for row, taken_at in rows
    ]


async def _own_received(db: AsyncSession, received_id: uuid.UUID, user: User) -> ReceivedPhoto:
    row = (
        await db.execute(
            select(ReceivedPhoto)
            .where(ReceivedPhoto.id == received_id, ReceivedPhoto.user_id == user.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="not_found")
    return row


async def _drop(db: AsyncSession, row: ReceivedPhoto) -> None:
    """Delete the box row and the recipient's copy for good: its stored objects first, then
    the rows. A box copy is on no entry (it can't be attached), so nothing else uses it. A
    storage error is raised and the rows stay, so the delete can be tried again."""
    import asyncio

    from app.services.photos import delete_object

    photo = await db.get(Photo, row.photo_id) if row.photo_id else None
    if photo is not None:
        loop = asyncio.get_running_loop()
        for key in (photo.s3_key, photo.thumbnail_s3_key, photo.display_s3_key):
            if key:
                await loop.run_in_executor(None, delete_object, key)
    await db.delete(row)
    if photo is not None:
        await db.delete(photo)
    await db.flush()


async def delete_received(db: AsyncSession, received_id: uuid.UUID, user: User) -> None:
    """Delete a photo from the box. Does not commit."""
    row = await _own_received(db, received_id, user)
    await _drop(db, row)


async def add_received(
    db: AsyncSession,
    received_id: uuid.UUID,
    user: User,
    diary: Diary,
    *,
    entry_id: uuid.UUID | None,
    entry_date: date | None,
) -> tuple[Entry, Photo]:
    """Put a box photo on an entry of *diary* (one of entry_id, entry_date), then take it
    out of the box.

    The diary's owner owns diary photos, so for someone else's diary the owner gets their
    own copy and the recipient's goes; for the recipient's own diary the photo just moves.
    The owner's plan decides whether the entry has room. Does not commit.
    """
    import asyncio

    from app.core.photo_crypto import PURPOSE_FULL, decrypt_stream, unwrap_dek
    from app.services.photo_ingest import UnsupportedPhoto, ingest_photo
    from app.services.photo_limits import ensure_photo_room
    from app.services.photos import get_object_bytes

    if (entry_id is None) == (entry_date is None):
        raise ValueError("add_received needs exactly one of entry_id or entry_date")
    row = await _own_received(db, received_id, user)
    mine = await db.get(Photo, row.photo_id) if row.photo_id else None
    if (
        row.status != "ready"
        or mine is None
        or mine.deleted_at is not None
        or mine.dek_ciphertext is None
    ):
        raise HTTPException(status_code=409, detail="not_ready")
    owner = await db.get(User, diary.owner_user_id)
    assert owner is not None

    if entry_id is not None:
        entry = (
            await db.execute(
                select(Entry).where(
                    Entry.id == entry_id, Entry.diary_id == diary.id, Entry.deleted_at.is_(None)
                )
            )
        ).scalar_one_or_none()
        if entry is None:
            raise HTTPException(status_code=404, detail="not_found")
    else:
        entry = Entry(
            diary_id=diary.id,
            entry_date=entry_date,
            body_source="llm",  # nothing a person wrote yet, as for a blank manual entry
            status="draft",
            created_by="manual",
            created_by_user_id=user.id,  # row 100: new for everyone else
        )
        db.add(entry)
        await db.flush()
    await ensure_photo_room(db, entry.id, owner)

    if owner.id == user.id:
        photo = mine
        await db.delete(row)
        await db.flush()
    else:
        loop = asyncio.get_running_loop()
        dek = unwrap_dek(mine.dek_ciphertext, mine.user_id)
        data = await loop.run_in_executor(
            None, lambda: decrypt_stream(get_object_bytes(mine.s3_key), dek, PURPOSE_FULL)
        )
        try:
            photo = await ingest_photo(
                db,
                owner=owner,
                data=data,
                source="shared",
                storage_of=owner,
                taken_at_fallback=mine.taken_at,
            )
        except UnsupportedPhoto:
            raise HTTPException(status_code=422, detail="unsupported_photo") from None
        del data
        # Not a deletion: the picture is in the diary now. After a restore the diary may not
        # have it, and then it must still be in the box (row 67).
        await db.execute(GOES_WITH_IT)
        await _drop(db, row)
    db.add(EntryPhoto(entry_id=entry.id, photo_id=photo.id, added_by_user_id=user.id))
    await db.flush()
    return entry, photo
