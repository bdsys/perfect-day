"""How much photo storage someone uses, and the check before a photo is added.

Design: docs/superpowers/specs/2026-12-24-photo-storage-limits-design.md. A photo on a live
entry counts toward the diary's owner; any other photo toward the person whose library it is
in. An entry that this person may not know about doesn't change what they use: their photo on
it counts as if it were on none (app/services/entry_access.py). Deleted photos count toward
nobody. Only the original file's size counts. The sum is made each time: there is no counter
to drift.
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel
from sqlalchemy import ColumnElement, Select, exists, func, select, union
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Diary, DiaryPermission, Entry, EntryPhoto, Photo, User
from app.services.entry_access import seen_by_member
from app.services.tier import limits_for, tier_limit_error

NEAR_FULL = 0.9


class StorageRoomOut(BaseModel):
    """All that someone who edits another person's diary is told."""

    near_full: bool
    full: bool


class StorageOut(StorageRoomOut):
    used_bytes: int
    limit_bytes: int
    photos: int


def _on_live_entry(
    user_id: uuid.UUID, *where: ColumnElement[bool]
) -> Select[tuple[uuid.UUID]]:
    """Photos on an entry *user_id* may know about, with neither it nor its diary in the trash.
    That they are in the diary is for *where* to say."""
    return (
        select(EntryPhoto.photo_id)
        .join(Entry, Entry.id == EntryPhoto.entry_id)
        .join(Diary, Diary.id == Entry.diary_id)
        .where(
            Entry.deleted_at.is_(None),
            Diary.deleted_at.is_(None),
            seen_by_member(user_id),
            *where,
        )
    )


async def in_use(
    db: AsyncSession, user_id: uuid.UUID, *where: ColumnElement[bool]
) -> tuple[int, int]:
    """(bytes, photos) counted toward *user_id*, among the photos matching *where*."""
    in_their_diaries = _on_live_entry(user_id, Diary.owner_user_id == user_id)
    on_anothers = _on_live_entry(
        user_id,
        Diary.owner_user_id != user_id,
        exists().where(
            DiaryPermission.diary_id == Diary.id, DiaryPermission.user_id == user_id
        ),
    )
    in_their_library = select(Photo.id).where(
        Photo.user_id == user_id, Photo.id.not_in(on_anothers)
    )
    # A union, not an OR: each half has its index. It also counts a photo in both once.
    counted = union(in_their_diaries, in_their_library).subquery()
    row = (
        await db.execute(
            select(func.coalesce(func.sum(Photo.bytes), 0), func.count())
            .select_from(Photo)
            .join(counted, counted.c[0] == Photo.id)
            .where(Photo.deleted_at.is_(None), *where)
        )
    ).one()
    return int(row[0]), int(row[1])


async def storage_out(db: AsyncSession, user: User) -> StorageOut:
    used, photos = await in_use(db, user.id)
    limit = limits_for(user.subscription_tier).storage_bytes
    return StorageOut(
        used_bytes=used,
        limit_bytes=limit,
        photos=photos,
        near_full=used >= limit * NEAR_FULL,
        full=used >= limit,
    )


async def counts_toward(db: AsyncSession, photo_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """Whether the photo is already part of what *user_id* uses."""
    return (await in_use(db, user_id, Photo.id == photo_id))[1] > 0


async def ensure_storage_room(
    db: AsyncSession, payer: User, adding: int, *, lock: bool = True
) -> None:
    """Raise the 403 ``tier_limit`` unless *adding* more bytes fit in *payer*'s plan.

    With *lock* the account's row is held until the caller commits, so of two photos added
    at once the second sees the first. Take an entry's lock before this one, never after.
    """
    tier = payer.subscription_tier
    if lock:
        # FOR NO KEY UPDATE: rows that only refer to the account can still be written.
        tier = (
            await db.execute(
                select(User.subscription_tier)
                .where(User.id == payer.id)
                .with_for_update(key_share=True)
            )
        ).scalar_one()
    limit = limits_for(tier).storage_bytes
    used, _ = await in_use(db, payer.id)
    if used + adding > limit:
        raise tier_limit_error(
            source="storage", limit=limit, current=used, needed=used + adding
        )
