"""Save the profile screen's choices: temperature unit, preset icon, profile photo.

Row 94: every uploaded picture is kept (up to AVATAR_KEEP_LIMIT) in `user_avatars`, and
`users.avatar_s3_key` / `avatar_dek_ciphertext` name the one in use. Choosing an icon or
the initial keeps the pictures; only deleting one (✕) removes its file.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, field_validator
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user_before_agreeing
from app.core.database import get_db
from app.core.text import InputModel
from app.middleware.rate_limit import AVATAR_UPLOAD_LIMIT, limiter
from app.models import AVATAR_ICONS, NotificationPreferences, User, UserAvatar
from app.routers.v1.photos import read_capped_body
from app.services.avatar import (
    AVATAR_KEEP_LIMIT,
    AVATAR_MISSING_FORGET,
    avatar_object_gone,
    delete_avatar_object,
    load_avatar,
    make_avatar_jpeg,
    store_avatar,
)
from app.services.deletion_records import GOES_WITH_IT
from app.services.photo_ingest import UnsupportedPhoto
from app.services.photos import delete_object
from app.services.profile import Theme, UserProfile, build_profile

router = APIRouter(prefix="/auth", tags=["profile"])


class ProfilePatch(InputModel):
    model_config = {"extra": "forbid"}

    temperature_unit: Literal["F", "C"] | None = None
    theme: Theme | None = None
    # The name a shared wish list shows ("shared by"). Cannot be blank or null.
    display_name: str | None = None
    # Absent: no change. Explicit null: use my initial.
    avatar_icon: str | None = None
    # Row 122: notices about comments and replies, and about reactions.
    notify_comments: bool | None = None
    notify_reactions: bool | None = None
    # Row 128: diary notifications (new drafts).
    notify_diary: bool | None = None
    # Row 127: the weekly round-up email, and the zone its Saturday 09:00 is read in (IANA name).
    notify_roundup: bool | None = None
    notify_self_share: bool | None = None
    time_zone: str | None = None
    # Row 158: whether GIFs in comments load by themselves.
    show_gifs: bool | None = None

    @field_validator("avatar_icon")
    @classmethod
    def _known_icon(cls, v: str | None) -> str | None:
        if v is not None and v not in AVATAR_ICONS:
            raise ValueError("unknown avatar icon")
        return v

    @field_validator("temperature_unit", mode="before")
    @classmethod
    def _unit_not_null(cls, v: object) -> object:
        if v is None:
            raise ValueError("temperature_unit cannot be null")
        return v

    @field_validator("theme", mode="before")
    @classmethod
    def _theme_not_null(cls, v: object) -> object:
        if v is None:
            raise ValueError("theme cannot be null")
        return v

    @field_validator(
        "notify_comments",
        "notify_reactions",
        "notify_diary",
        "notify_roundup",
        "notify_self_share",
        mode="before",
    )
    @classmethod
    def _notices_not_null(cls, v: object) -> object:
        if v is None:
            raise ValueError("a notice setting cannot be null")
        return v

    @field_validator("show_gifs", mode="before")
    @classmethod
    def _gifs_not_null(cls, v: object) -> object:
        if v is None:
            raise ValueError("show_gifs cannot be null")
        return v

    @field_validator("time_zone")
    @classmethod
    def _known_zone(cls, v: str | None) -> str:
        try:
            if not v:
                raise ValueError
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            raise ValueError("unknown time zone") from None
        return v

    @field_validator("display_name")
    @classmethod
    def _name_not_blank(cls, v: str | None) -> str:
        name = (v or "").strip()
        if not name or len(name) > 100:
            raise ValueError("display_name must be 1 to 100 characters")
        return name


async def _lock(db: AsyncSession, user: User) -> None:
    """Re-read the user row and lock it until commit, so two avatar changes at once
    (two tabs, a double tap) are applied one after the other.

    FOR NO KEY UPDATE: rows that point at the user (a refresh token being saved) are not
    blocked. Never hold it across a storage call (row 94 review): a hung store would
    hold the person's account for minutes.
    """
    await db.refresh(user, with_for_update={"key_share": True})


_GONE_CODES = ("NoSuchKey", "404", "NotFound")
_STORAGE_ERRORS = (ClientError, BotoCoreError)


def _storage_unavailable() -> HTTPException:
    return HTTPException(status_code=503, detail="storage_unavailable")


class KeptAvatarOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    in_use: bool


async def _rows(db: AsyncSession, user: User) -> list[UserAvatar]:
    result = await db.execute(
        select(UserAvatar)
        .where(UserAvatar.user_id == user.id)
        .order_by(UserAvatar.created_at.desc(), UserAvatar.id)
    )
    return list(result.scalars().all())


async def _visible_count(db: AsyncSession, user: User) -> int:
    return (
        await db.execute(
            select(func.count())
            .select_from(UserAvatar)
            .where(UserAvatar.user_id == user.id, UserAvatar.missing_since.is_(None))
        )
    ).scalar_one()


async def _ensure_pointer_row(db: AsyncSession, user: User) -> None:
    """Rollback repair: a picture set by the release before row 94 has no row yet. Give
    it one (even past the limit) so it is listed and never left behind. Under the lock."""
    if user.avatar_s3_key is None or user.avatar_dek_ciphertext is None:
        return
    found = await db.execute(select(UserAvatar.id).where(UserAvatar.s3_key == user.avatar_s3_key))
    if found.first() is None:
        db.add(
            UserAvatar(
                user_id=user.id,
                s3_key=user.avatar_s3_key,
                dek_ciphertext=user.avatar_dek_ciphertext,
            )
        )
        await db.flush()


async def _mark_gone(db: AsyncSession, user: User, row: UserAvatar, now: datetime) -> None:
    """Storage says the file is gone: hide the row; after AVATAR_MISSING_FORGET, forget
    it (and go back to the initial if it was in use). Under the lock."""
    if row.missing_since is None:
        row.missing_since = now
        return
    if now - row.missing_since < AVATAR_MISSING_FORGET:
        return
    # They didn't delete it: an older backup that still has the file may bring it back.
    await db.execute(GOES_WITH_IT)
    if user.avatar_s3_key == row.s3_key:
        user.avatar_s3_key = None
        user.avatar_dek_ciphertext = None
    await db.delete(row)
    await db.flush()


async def _reconcile(db: AsyncSession, user: User) -> None:
    """Add the rollback row, look at each row's file with no lock held, then apply what
    was found under the lock (only to rows whose file is still the one looked at).

    Only "no such object" hides a row; any other storage failure changes nothing (503).
    Ends holding the lock, for the caller to commit.
    """
    await _lock(db, user)
    await _ensure_pointer_row(db, user)
    looked = [(r.id, r.s3_key) for r in await _rows(db, user)]
    await db.commit()  # release the lock before talking to storage

    loop = asyncio.get_running_loop()
    found: dict[uuid.UUID, tuple[str, bool]] = {}
    for row_id, key in looked:
        try:
            found[row_id] = (key, await loop.run_in_executor(None, avatar_object_gone, key))
        except _STORAGE_ERRORS:
            raise _storage_unavailable() from None

    await _lock(db, user)
    now = datetime.now(UTC)
    for row in await _rows(db, user):
        seen = found.get(row.id)
        if seen is None or seen[0] != row.s3_key:
            continue
        if seen[1]:
            await _mark_gone(db, user, row, now)
        elif row.missing_since is not None:
            row.missing_since = None
    await db.flush()


async def _own_row(db: AsyncSession, user: User, avatar_id: uuid.UUID) -> UserAvatar:
    row = (
        await db.execute(
            select(UserAvatar).where(UserAvatar.id == avatar_id, UserAvatar.user_id == user.id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="not_found")
    return row


async def _hide_after_404(db: AsyncSession, user: User, s3_key: str) -> None:
    """A fetch found the file gone: mark its row as the list would, then commit."""
    await _lock(db, user)
    await _ensure_pointer_row(db, user)
    row = (
        await db.execute(
            select(UserAvatar).where(UserAvatar.s3_key == s3_key, UserAvatar.user_id == user.id)
        )
    ).scalar_one_or_none()
    if row is not None:
        await _mark_gone(db, user, row, datetime.now(UTC))
    await db.commit()


@router.patch("/me", response_model=UserProfile)
async def patch_me(
    body: ProfilePatch,
    user: User = Depends(get_current_user_before_agreeing),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> UserProfile:
    fields = body.model_fields_set
    if "avatar_icon" in fields:
        await _lock(db, user)
        await _ensure_pointer_row(db, user)  # the picture stays kept
        user.avatar_s3_key = None
        user.avatar_dek_ciphertext = None
        user.avatar_icon = body.avatar_icon
    if "temperature_unit" in fields and body.temperature_unit is not None:
        user.temperature_unit = body.temperature_unit
    if "theme" in fields and body.theme is not None:
        user.theme = body.theme
    if "display_name" in fields and body.display_name is not None:
        user.display_name = body.display_name
    if body.notify_comments is not None:
        user.notify_comments = body.notify_comments
    if body.notify_reactions is not None:
        user.notify_reactions = body.notify_reactions
    if body.notify_diary is not None:
        user.notify_diary = body.notify_diary
    if body.notify_roundup is not None:
        user.notify_roundup = body.notify_roundup
    if body.notify_self_share is not None:
        user.notify_self_share = body.notify_self_share
    if body.show_gifs is not None:
        user.show_gifs = body.show_gifs
    if body.time_zone is not None:
        # The preferences row may not exist yet: create it, or update it, in one statement.
        await db.execute(
            pg_insert(NotificationPreferences)
            .values(user_id=user.id, timezone=body.time_zone)
            .on_conflict_do_update(
                index_elements=[NotificationPreferences.user_id],
                set_={"timezone": body.time_zone},
            )
        )
    await db.commit()
    return await build_profile(db, user)


def _limit_reached() -> HTTPException:
    return HTTPException(
        status_code=409, detail={"code": "avatar_limit", "details": {"limit": AVATAR_KEEP_LIMIT}}
    )


@router.put("/me/avatar", response_model=UserProfile)
@limiter.limit(AVATAR_UPLOAD_LIMIT)
async def put_avatar(
    request: Request,
    user: User = Depends(get_current_user_before_agreeing),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> UserProfile:
    """Upload a picture (same types and cap as photos), keep it, and use it. Refused with
    409 `avatar_limit` once AVATAR_KEEP_LIMIT are kept: never deletes one to make room."""
    data = await read_capped_body(request)
    loop = asyncio.get_running_loop()
    try:
        jpeg = await loop.run_in_executor(None, make_avatar_jpeg, data)
    except UnsupportedPhoto:
        raise HTTPException(status_code=415, detail="unsupported_mime") from None
    # A quick look first, so a full row is refused before anything is stored.
    await _lock(db, user)
    await _ensure_pointer_row(db, user)
    full = await _visible_count(db, user) >= AVATAR_KEEP_LIMIT
    await db.commit()
    if full:
        raise _limit_reached()
    key, wrapped = await loop.run_in_executor(None, store_avatar, user.id, jpeg)
    try:
        # Storing is slow and runs outside the lock: count again under it.
        await _lock(db, user)
        if await _visible_count(db, user) >= AVATAR_KEEP_LIMIT:
            await db.rollback()
            await loop.run_in_executor(None, delete_avatar_object, key)
            raise _limit_reached()
        db.add(UserAvatar(user_id=user.id, s3_key=key, dek_ciphertext=wrapped))
        user.avatar_icon = None
        user.avatar_s3_key = key
        user.avatar_dek_ciphertext = wrapped
        await db.commit()
    except HTTPException:
        raise
    except Exception:
        await loop.run_in_executor(None, delete_avatar_object, key)  # no orphan
        raise
    return await build_profile(db, user)


async def _jpeg(user: User, s3_key: str, wrapped: bytes) -> bytes | None:
    """The decrypted picture, or None when storage says the file is gone."""
    user_id = user.id
    try:
        return await asyncio.get_running_loop().run_in_executor(
            None, lambda: load_avatar(s3_key, wrapped, user_id)
        )
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") in _GONE_CODES:
            return None
        raise _storage_unavailable() from None
    except BotoCoreError:
        raise _storage_unavailable() from None


def _image(jpeg: bytes) -> Response:
    return Response(
        content=jpeg, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"}
    )


@router.get("/me/avatar")
async def get_avatar(
    user: User = Depends(get_current_user_before_agreeing),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    """The owner's picture in use. Only ever their own: the key comes from their row."""
    if user.avatar_s3_key is None or user.avatar_dek_ciphertext is None:
        raise HTTPException(status_code=404, detail="not_found")
    key = user.avatar_s3_key
    jpeg = await _jpeg(user, key, user.avatar_dek_ciphertext)
    if jpeg is None:
        await _hide_after_404(db, user, key)
        raise HTTPException(status_code=404, detail="not_found")
    return _image(jpeg)


@router.delete("/me/avatar", response_model=UserProfile)
async def delete_avatar(
    user: User = Depends(get_current_user_before_agreeing),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> UserProfile:
    """Use my initial: stop using a picture or icon. Kept pictures stay (row 94)."""
    await _lock(db, user)
    await _ensure_pointer_row(db, user)
    user.avatar_s3_key = None
    user.avatar_dek_ciphertext = None
    user.avatar_icon = None
    await db.commit()
    return await build_profile(db, user)


@router.get("/me/avatars", response_model=list[KeptAvatarOut])
async def list_avatars(
    user: User = Depends(get_current_user_before_agreeing),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[KeptAvatarOut]:
    """The owner's kept pictures, newest first. No storage keys in the answer."""
    await _reconcile(db, user)
    rows = [r for r in await _rows(db, user) if r.missing_since is None]
    in_use = user.avatar_s3_key
    out = [KeptAvatarOut(id=r.id, created_at=r.created_at, in_use=r.s3_key == in_use) for r in rows]
    await db.commit()
    return out


@router.get("/me/avatars/{avatar_id}")
async def get_kept_avatar(
    avatar_id: uuid.UUID,
    user: User = Depends(get_current_user_before_agreeing),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    """One kept picture, owner only (another person's id is 404)."""
    row = await _own_row(db, user, avatar_id)
    key, wrapped = row.s3_key, row.dek_ciphertext
    await db.commit()
    jpeg = await _jpeg(user, key, wrapped)
    if jpeg is None:
        await _hide_after_404(db, user, key)
        raise HTTPException(status_code=404, detail="not_found")
    return _image(jpeg)


@router.put("/me/avatars/{avatar_id}/use", response_model=UserProfile)
async def use_avatar(
    avatar_id: uuid.UUID,
    user: User = Depends(get_current_user_before_agreeing),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> UserProfile:
    """Use a kept picture again, with no upload and no storage call: a picture whose file
    is gone is found when the list or the picture is next read."""
    await _lock(db, user)
    await _ensure_pointer_row(db, user)
    row = await _own_row(db, user, avatar_id)
    if row.missing_since is not None:
        await db.commit()
        raise HTTPException(status_code=404, detail="not_found")
    user.avatar_icon = None
    user.avatar_s3_key = row.s3_key
    user.avatar_dek_ciphertext = row.dek_ciphertext
    await db.commit()
    return await build_profile(db, user)


@router.delete("/me/avatars/{avatar_id}", response_model=UserProfile)
async def delete_kept_avatar(
    avatar_id: uuid.UUID,
    user: User = Depends(get_current_user_before_agreeing),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> UserProfile:
    """✕: delete a kept picture for good. The file goes first, then the row, so a storage
    failure (503) leaves both and the person can try again; nothing is left behind."""
    await _lock(db, user)
    await _ensure_pointer_row(db, user)
    key = (await _own_row(db, user, avatar_id)).s3_key
    await db.commit()  # release the lock before talking to storage
    try:
        await asyncio.get_running_loop().run_in_executor(None, delete_object, key)
    except Exception:  # noqa: BLE001 - any storage failure: keep the row, ask to retry
        raise _storage_unavailable() from None
    await _lock(db, user)
    row = await _own_row(db, user, avatar_id)  # 404 if a second ✕ got there first
    if user.avatar_s3_key == row.s3_key:
        user.avatar_s3_key = None
        user.avatar_dek_ciphertext = None
    await db.delete(row)
    await db.commit()
    return await build_profile(db, user)
