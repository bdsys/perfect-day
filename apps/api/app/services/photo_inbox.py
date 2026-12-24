"""The photo inbox (row 126): photos someone gave the caller, waiting to be filed.

Two kinds in one list, each keeping its own rules:
- a guest's photo belongs to a diary, and only that diary's owner and acting editors may
  know it exists (`sharing.managed_diaries`, the one rule for the list and the count);
- a photo another parent sent belongs to the account that opened the link.

Nothing is stored for the inbox, so a person removed from a diary stops seeing its photos
on their next read. Pictures, adding and deleting stay with each kind's own endpoints.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Diary, GuestPhoto, ReceivedPhoto, User
from app.services.guest_photos import GuestPhotoOut, processing_count, review_photos
from app.services.photo_shares import ReceivedPhotoOut, list_received
from app.services.read_only import read_only_ids_for_owners
from app.services.sharing import managed_diaries
from app.services.tier import PLAN_NAMES


class InboxGuestPhoto(GuestPhotoOut):
    kind: Literal["guest"] = "guest"
    diary_id: uuid.UUID


class InboxSentPhoto(ReceivedPhotoOut):
    kind: Literal["sent"] = "sent"


InboxPhoto = Annotated[InboxGuestPhoto | InboxSentPhoto, Field(discriminator="kind")]


class InboxDiary(BaseModel):
    """What a guest photo's card needs to know about its diary."""

    id: uuid.UUID
    name: str
    read_only: bool  # over its owner's plan: adding is refused, deleting is not
    plan_name: str


class PhotoInboxOut(BaseModel):
    photos: list[InboxPhoto]  # newest first
    processing: int  # guests' photos sent and being prepared; not yet in `photos`
    diaries: list[InboxDiary]  # those of the guests' photos, and the one asked for


async def _diaries_out(
    db: AsyncSession, diaries: list[Diary], tiers: dict[uuid.UUID, str]
) -> list[InboxDiary]:
    """*tiers*: each diary's owner's plan, by diary."""
    read_only = await read_only_ids_for_owners(db, {d.owner_user_id: tiers[d.id] for d in diaries})
    return [
        InboxDiary(
            id=d.id,
            name=d.name,
            read_only=d.id in read_only,
            plan_name=PLAN_NAMES.get(tiers[d.id], PLAN_NAMES["free"]),
        )
        for d in sorted(diaries, key=lambda d: (d.name.casefold(), d.id))
    ]


async def photo_inbox(
    db: AsyncSession, user: User, *, only: uuid.UUID | None = None
) -> PhotoInboxOut:
    """Everything waiting for *user*; with *only*, one diary's guest photos.

    *only* narrows the diaries the person manages and never widens them; the router
    answers 403 or 404 first for one they don't.
    """
    managed = [(d, tier) for d, tier in await managed_diaries(db, user.id) if only in (None, d.id)]
    diaries = [d for d, _ in managed]
    guests = [
        InboxGuestPhoto(**photo.model_dump(), diary_id=diary_id)
        for diary_id, photo in await review_photos(db, diaries)
    ]
    sent = (
        [InboxSentPhoto(**photo.model_dump()) for photo in await list_received(db, user)]
        if only is None
        else []
    )
    shown = {photo.diary_id for photo in guests} | ({only} if only else set())
    return PhotoInboxOut(
        photos=sorted(
            [*guests, *sent],
            key=lambda p: p.created_at if isinstance(p, InboxGuestPhoto) else p.received_at,
            reverse=True,
        ),
        processing=await processing_count(db, diaries),
        diaries=await _diaries_out(
            db, [d for d in diaries if d.id in shown], {d.id: tier for d, tier in managed}
        ),
    )


async def waiting_photos(db: AsyncSession, user_id: uuid.UUID) -> int:
    """The number on the header: photos of both kinds ready to file. The same diaries and
    the same `ready` as the list, so the two can't disagree."""
    diary_ids = [d.id for d, _ in await managed_diaries(db, user_id)]
    guests = (
        select(func.count())
        .select_from(GuestPhoto)
        .where(GuestPhoto.diary_id.in_(diary_ids), GuestPhoto.status == "ready")
        .scalar_subquery()
    )
    sent = (
        select(func.count())
        .select_from(ReceivedPhoto)
        .where(ReceivedPhoto.user_id == user_id, ReceivedPhoto.status == "ready")
        .scalar_subquery()
    )
    return (await db.execute(select(guests + sent))).scalar_one()
