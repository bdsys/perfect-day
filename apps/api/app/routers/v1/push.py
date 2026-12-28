"""Phone notices, for the browser that asks: is it possible, on, off.

Under /auth so the browser sends its refresh cookie (path /v1/auth): that names the sign-in
the subscription belongs to, and ending that sign-in ends the notices
(app/services/entry_notices.py). The browser's push address is personal data: it travels in
bodies only, never in a URL, where the access log would keep it.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user_before_agreeing
from app.core.database import get_db
from app.core.security import hash_token
from app.core.text import InputModel
from app.middleware.rate_limit import PUSH_SUBSCRIBE_LIMIT, limiter
from app.models import Diary, DiaryPermission, PushSubscription, RefreshToken, User
from app.services.entry_notices import session_lives
from app.services.web_push import MAX_ENDPOINT, public_key, relay_of, valid_browser_keys

router = APIRouter(prefix="/auth/me/push", tags=["push"])

MAX_DEVICES = 10


class PushOut(BaseModel):
    # Whether to offer it at all: the server has a key and someone shares a diary with them.
    available: bool
    public_key: str | None


class EndpointIn(InputModel):
    endpoint: str = Field(max_length=MAX_ENDPOINT)


class BrowserKeys(InputModel):
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


class SubscriptionIn(EndpointIn):
    """What the browser's PushSubscription.toJSON() gives."""

    keys: BrowserKeys


class OnOut(BaseModel):
    on: bool


async def _state(db: AsyncSession, user: User) -> PushOut:
    key = public_key()
    follows = key and await db.scalar(
        select(DiaryPermission.id)
        .join(Diary, Diary.id == DiaryPermission.diary_id)
        .where(
            DiaryPermission.user_id == user.id,
            Diary.owner_user_id != user.id,
            Diary.deleted_at.is_(None),
        )
        .limit(1)
    )
    return PushOut(available=bool(follows), public_key=key if follows else None)


async def _session(db: AsyncSession, user: User, refresh_token: str | None) -> uuid.UUID:
    """The sign-in this browser is using. The cookie may have just been replaced by another
    tab's refresh, so any token of the family will do."""
    family = None
    if refresh_token:
        family = await db.scalar(
            select(RefreshToken.family_id).where(
                RefreshToken.token_hash == hash_token(refresh_token),
                RefreshToken.user_id == user.id,
            )
        )
    if family is None:
        raise HTTPException(status_code=409, detail="no_session")
    return family


@router.get("", response_model=PushOut)
async def push_state(
    user: User = Depends(get_current_user_before_agreeing),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PushOut:
    return await _state(db, user)


@router.put("", status_code=204)
@limiter.limit(PUSH_SUBSCRIBE_LIMIT)
async def turn_on(
    request: Request,
    body: SubscriptionIn,
    refresh_token: str | None = Cookie(default=None),
    user: User = Depends(get_current_user_before_agreeing),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    if not (await _state(db, user)).available:
        raise HTTPException(status_code=409, detail="push_unavailable")
    if relay_of(body.endpoint) is None:
        raise HTTPException(status_code=422, detail="unsupported_push_service")
    if not valid_browser_keys(body.keys.p256dh, body.keys.auth):
        raise HTTPException(status_code=422, detail="invalid_keys")
    # A browser has one subscription: if someone else used it before, it is this person's now.
    values = {
        "user_id": user.id,
        "session_family_id": await _session(db, user, refresh_token),
        "p256dh": body.keys.p256dh,
        "auth": body.keys.auth,
        "created_at": datetime.now(UTC),
    }
    await db.execute(
        insert(PushSubscription)
        .values(id=uuid.uuid4(), endpoint=body.endpoint, **values)
        .on_conflict_do_update(index_elements=[PushSubscription.endpoint], set_=values)
    )
    newest = (
        select(PushSubscription.id)
        .where(PushSubscription.user_id == user.id)
        .order_by(PushSubscription.created_at.desc(), PushSubscription.id)
        .limit(MAX_DEVICES)
    )
    await db.execute(
        delete(PushSubscription)
        .where(PushSubscription.user_id == user.id, PushSubscription.id.not_in(newest))
        .execution_options(synchronize_session=False)
    )
    await db.commit()


@router.post("/check", response_model=OnOut)
async def check(
    body: EndpointIn,
    refresh_token: str | None = Cookie(default=None),
    user: User = Depends(get_current_user_before_agreeing),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> OnOut:
    """Whether this browser gets this person's notices. If so they now belong to the sign-in
    in use, which may be a newer one than they were turned on in."""
    result = await db.execute(
        update(PushSubscription)
        .where(
            PushSubscription.endpoint == body.endpoint,
            PushSubscription.user_id == user.id,
            session_lives(),  # one from before "Log out on all devices" is not revived
        )
        .values(session_family_id=await _session(db, user, refresh_token))
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    return OnOut(on=getattr(result, "rowcount", 0) == 1)


@router.post("/off", status_code=204)
async def turn_off(
    body: EndpointIn,
    user: User = Depends(get_current_user_before_agreeing),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    # POST, not DELETE: a proxy can drop a DELETE's body.
    await db.execute(
        delete(PushSubscription).where(
            PushSubscription.endpoint == body.endpoint, PushSubscription.user_id == user.id
        )
    )
    await db.commit()
