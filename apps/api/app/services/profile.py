"""The signed-in person's profile: what `/me` returns and how the avatar is described."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Literal, cast

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin import status_store
from app.core.agreement import latest_version, missed_changes, must_agree
from app.models import AdminStatus, EmailToken, NotificationPreferences, User


class AvatarPhoto(BaseModel):
    kind: Literal["photo"]


class AvatarIcon(BaseModel):
    kind: Literal["icon"]
    name: str


class AvatarInitial(BaseModel):
    kind: Literal["initial"]


Theme = Literal["system", "light", "dark"]


class UserProfile(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str | None
    subscription_tier: str
    is_admin: bool
    email_verified_at: datetime | None
    email_verified: bool
    temperature_unit: Literal["F", "C"]
    theme: Theme
    avatar: AvatarPhoto | AvatarIcon | AvatarInitial
    # The exact moment the account is deleted, while it is pending deletion; else None.
    deletion_scheduled_for: datetime | None = None
    # When the account agreed to the AI (row 112); None until it has.
    ai_agreed_at: datetime | None = None
    # Row 133: whether the app waits for them to agree, what agreeing now accepts, and a
    # sentence for each change since they last did (none if they never agreed at all).
    agreement_needed: bool = False
    agreement_version: int = 0
    agreement_changes: list[str] = []
    # Row 122: whether the bell and the Diaries page tell them about each.
    notify_comments: bool = True
    notify_reactions: bool = True
    # Row 128: whether the bell tells them about new drafts.
    notify_diary: bool = True
    # Row 127: the weekly round-up, and the zone its Saturday 09:00 is read in (None until set).
    notify_roundup: bool = True
    # Row 169: the email before an entry shares itself.
    notify_self_share: bool = True
    time_zone: str | None = None
    # Row 158: whether GIFs in comments load by themselves.
    show_gifs: bool = True
    # R23: unconfirmed and a confirm link is out (unused, unexpired), so "we sent a link"
    # is true. Accounts from before row 127 were never sent one.
    confirm_pending: bool = False
    # Row 67: the night Perfect Day was restored from, for two weeks after a restore.
    restored_from: date | None = None


# How long people are told that we went back to a backup.
TELL_RESTORED = timedelta(days=14)


def _avatar(user: User) -> AvatarPhoto | AvatarIcon | AvatarInitial:
    if user.avatar_s3_key is not None:
        return AvatarPhoto(kind="photo")
    if user.avatar_icon is not None:
        return AvatarIcon(kind="icon", name=user.avatar_icon)
    return AvatarInitial(kind="initial")


class PersonOut(BaseModel):
    """Someone as other people in a diary see them (row 121): never their email
    address (`member_name`)."""

    id: uuid.UUID
    name: str
    avatar: AvatarPhoto | AvatarIcon | AvatarInitial


def member_name(user: User | None) -> str:
    """What other people in a diary call them, its owner too (rows 122 and 125): never their
    email address. `person_name` is for the owner, about people they invited by email."""
    return ((user.display_name if user else None) or "").strip() or "Someone"


def has_name(user: User) -> bool:
    return bool((user.display_name or "").strip())


def need_a_name(user: User) -> None:
    """409 `display_name_required` unless *user*, the caller, has a name for others to see."""
    if not has_name(user):
        raise HTTPException(
            status_code=409,
            detail={"code": "display_name_required", "details": {"caller_is_owner": True}},
        )


def member_out(user: User) -> PersonOut:
    return PersonOut(id=user.id, name=member_name(user), avatar=_avatar(user))


def user_profile(
    user: User, time_zone: str | None = None, confirm_pending: bool = False
) -> UserProfile:
    """Build the profile. Callers reach this through the grace dependency, which has
    already refused blocked accounts, so a set `deleted_at` here means pending."""
    return UserProfile(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        subscription_tier=user.subscription_tier,
        is_admin=user.is_admin,
        email_verified_at=user.email_verified_at,
        email_verified=user.email_verified_at is not None,
        temperature_unit="C" if user.temperature_unit == "C" else "F",
        theme=cast(Theme, user.theme),
        avatar=_avatar(user),
        deletion_scheduled_for=user.hard_delete_after if user.deleted_at is not None else None,
        ai_agreed_at=user.ai_agreed_at,
        agreement_needed=must_agree(user),
        agreement_version=latest_version(),
        agreement_changes=[c.text for c in missed_changes(user)],
        notify_comments=user.notify_comments,
        notify_reactions=user.notify_reactions,
        notify_diary=user.notify_diary,
        notify_roundup=user.notify_roundup,
        notify_self_share=user.notify_self_share,
        show_gifs=user.show_gifs,
        time_zone=time_zone,
        confirm_pending=confirm_pending,
    )


async def build_profile(db: AsyncSession, user: User) -> UserProfile:
    """`user_profile` plus the time zone, which lives in `notification_preferences` (a row a
    person may not have yet), and whether a confirm link is out."""
    zone = (
        await db.execute(
            select(NotificationPreferences.timezone).where(
                NotificationPreferences.user_id == user.id
            )
        )
    ).scalar_one_or_none()
    pending = False
    if user.email_verified_at is None:
        pending = bool(
            await db.scalar(
                select(EmailToken.id)
                .where(
                    EmailToken.user_id == user.id,
                    EmailToken.purpose == "confirm",
                    EmailToken.used_at.is_(None),
                    EmailToken.expires_at > datetime.now(UTC),
                )
                .limit(1)
            )
        )
    profile = user_profile(user, zone, pending)
    profile.restored_from = await _restored_from(db, user)
    return profile


async def recently_restored(db: AsyncSession) -> bool:
    """For the sign-in page: a changed password may be the old one again."""
    row = await db.get(AdminStatus, status_store.LAST_RESTORE)
    return row is not None and (
        datetime.now(UTC) - datetime.fromisoformat(row.value["at"]) < TELL_RESTORED
    )


async def _restored_from(db: AsyncSession, user: User) -> date | None:
    """The night of the last restore, unless it is old or they joined after it."""
    row = await db.get(AdminStatus, status_store.LAST_RESTORE)
    if row is None:
        return None
    at = datetime.fromisoformat(row.value["at"])
    if user.created_at >= at or datetime.now(UTC) - at >= TELL_RESTORED:
        return None
    return date.fromisoformat(row.value["night"])
