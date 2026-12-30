"""Send photos to another parent (tracker row 72), by a link or to a friend by name (row 147):
the sender's endpoints."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models import Entry, PhotoShare, User
from app.routers.v1.diaries import _get_diary_or_404
from app.routers.v1.entries import _lock_status
from app.services import photo_shares as shares
from app.services.entry_access import JUST_US, can_see, may_edit
from app.services.photo_shares import (
    SHARE_DAYS,
    ClaimIn,
    ClaimOut,
    PhotoShareCreate,
    PhotoShareOut,
    ReceivedPhotoOut,
    check_photos_on_entry,
    ensure_photo_share_allowed,
    new_share,
    photo_share_out,
)
from app.services.profile import need_a_name
from app.services.public_links import create_link, revoke_links
from app.services.read_only import ensure_diary_writable

router = APIRouter(tags=["photo-shares"])


def _now() -> datetime:
    """The clock for this router; tests replace it."""
    return datetime.now(tz=UTC)


async def _entry_for_manager(db: AsyncSession, entry_id: uuid.UUID, user: User):
    """The live entry and its diary, if *user* is its owner or an acting editor; else 404/403."""
    entry = (
        await db.execute(select(Entry).where(Entry.id == entry_id, Entry.deleted_at.is_(None)))
    ).scalar_one_or_none()
    if entry is None:
        raise HTTPException(status_code=404, detail="not_found")
    diary, role = await _get_diary_or_404(entry.diary_id, user, db)
    if not can_see(role, entry.status):
        raise HTTPException(status_code=404, detail="not_found")
    if not may_edit(role):
        raise HTTPException(status_code=403, detail="forbidden")
    return entry, diary, role


@router.post(
    "/entries/{entry_id}/photo-shares",
    response_model=PhotoShareOut,
    status_code=status.HTTP_201_CREATED,
)
async def send_photos(
    entry_id: uuid.UUID,
    body: PhotoShareCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PhotoShareOut:
    entry, diary, role = await _entry_for_manager(db, entry_id, user)
    if body.friend_id is not None:
        # They have the photos at once; a link looks at the entry again when it is opened.
        await _lock_status(db, entry)
    if entry.status == JUST_US:
        raise HTTPException(status_code=409, detail="just_us")
    now = _now()
    await ensure_diary_writable(db, diary)
    # The link names who sent it, so the sender (owner or editor) needs a name of their own.
    need_a_name(user)
    await check_photos_on_entry(db, entry, body.photo_ids)
    received: list[uuid.UUID] = []
    if body.friend_id is not None:
        share, received = await shares.send_to_friend(
            db, entry, body.photo_ids, user, body.friend_id, now
        )
    else:
        await ensure_photo_share_allowed(db, diary, now)
        share = new_share(entry, user, now)
        db.add(share)
        await db.flush()
        shares.add_items(db, share, body.photo_ids)
        await create_link(db, diary_id=diary.id, kind="photo_share", target_id=share.id)
    await db.flush()
    out = await photo_share_out(db, share, now)
    await db.commit()
    for rid in received:
        shares.queue_shared_photo(rid)
    return out


@router.get("/entries/{entry_id}/photo-shares", response_model=list[PhotoShareOut])
async def list_photo_shares(
    entry_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[PhotoShareOut]:
    """Links made from this entry in the last week, newest first, opened ones included."""
    entry, _, _ = await _entry_for_manager(db, entry_id, user)
    now = _now()
    shares = (
        (
            await db.execute(
                select(PhotoShare)
                .where(
                    PhotoShare.entry_id == entry.id,
                    PhotoShare.created_at > now - timedelta(days=SHARE_DAYS),
                )
                .order_by(PhotoShare.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [await photo_share_out(db, s, now) for s in shares]


@router.delete("/photo-shares/{share_id}", status_code=status.HTTP_204_NO_CONTENT)
async def turn_off_photo_share(
    share_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    """Turn the link off. Photos already handed over stay with the person who has them."""
    share = (
        await db.execute(select(PhotoShare).where(PhotoShare.id == share_id))
    ).scalar_one_or_none()
    if share is None or share.diary_id is None:  # sent from a library: there is no link
        raise HTTPException(status_code=404, detail="not_found")
    _, role = await _get_diary_or_404(share.diary_id, user, db)
    if not may_edit(role):  # links are never shown to them: say nothing about this one
        raise HTTPException(status_code=404, detail="not_found")
    await revoke_links(db, kind="photo_share", target_id=share.id)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/photo-shares/claim", response_model=ClaimOut)
async def claim_photo_share(
    body: ClaimIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> ClaimOut:
    """Open a share link while signed in: its photos become this account's own copies.

    The token comes in the body, so it never appears in an access-log path.
    """
    received, of, ids = await shares.claim_share(db, body.token, user, _now())
    await db.commit()
    for rid in ids:
        shares.queue_shared_photo(rid)
    return ClaimOut(received=received, of=of)


# ---------------------------------------------------------------------------
# Shared with you
# ---------------------------------------------------------------------------


class AddReceivedIn(BaseModel):
    diary_id: uuid.UUID
    entry_id: uuid.UUID | None = None
    entry_date: date | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> AddReceivedIn:
        if (self.entry_id is None) == (self.entry_date is None):
            raise ValueError("send exactly one of entry_id or entry_date")
        return self


class AddedOut(BaseModel):
    entry_id: uuid.UUID
    photo_id: uuid.UUID


@router.get("/received-photos", response_model=list[ReceivedPhotoOut])
async def list_received_photos(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[ReceivedPhotoOut]:
    """The caller's Shared-with-you box, newest first. Images: GET /v1/photos/{photo_id}."""
    return await shares.list_received(db, user)


@router.delete("/received-photos/{received_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_received_photo(
    received_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    await shares.delete_received(db, received_id, user)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/received-photos/{received_id}/add",
    response_model=AddedOut,
    status_code=status.HTTP_201_CREATED,
)
async def add_received_photo(
    received_id: uuid.UUID,
    body: AddReceivedIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> AddedOut:
    """Put a box photo on an entry of a diary the caller owns or edits."""
    diary, role = await _get_diary_or_404(body.diary_id, user, db)
    if role == "viewer":
        raise HTTPException(status_code=403, detail="forbidden")
    await ensure_diary_writable(db, diary)
    entry, photo = await shares.add_received(
        db, received_id, user, diary, entry_id=body.entry_id, entry_date=body.entry_date
    )
    await db.commit()
    if body.entry_date is not None:
        # Work out the new entry's place (home place, for now) so it gets weather.
        from app.workers.tasks import queue_location_refresh

        queue_location_refresh(entry.id)
    return AddedOut(entry_id=entry.id, photo_id=photo.id)
