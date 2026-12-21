"""Confirm your email, and the round-up's one-click unsubscribe (row 127)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.config import get_settings
from app.core.database import get_db
from app.middleware.rate_limit import auth_limiter
from app.models import EmailOutbox, User
from app.services.email.roundup import check_unsubscribe
from app.services.email.tokens import consume_token, send_confirm

router = APIRouter(prefix="/auth/email", tags=["email"])
# Signed-out links from inside an email, outside /auth.
unsubscribe_router = APIRouter(prefix="/email", tags=["email"])

_AUTH_RATE_LIMIT = get_settings().rate_limit_auth
CONFIRM_KIND = "confirm_email"


class ConfirmRequest(BaseModel):
    token: str


class ConfirmResponse(BaseModel):
    email_verified: bool


def _error(status_code: int, code: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code})


@router.post("/confirm", response_model=ConfirmResponse)
@auth_limiter.limit(_AUTH_RATE_LIMIT)
async def confirm(
    request: Request,
    body: ConfirmRequest,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> ConfirmResponse:
    """Works signed out: the link is opened from a mail app."""
    now = datetime.now(tz=UTC)
    user = await consume_token(db, body.token, "confirm", now)
    if user is None:
        raise _error(status.HTTP_400_BAD_REQUEST, "token_invalid")
    if user.email_verified_at is None:
        user.email_verified_at = now
    return ConfirmResponse(email_verified=True)


async def _sent_since(db: AsyncSession, user: User, since: datetime) -> int:
    res = await db.execute(
        select(func.count())
        .select_from(EmailOutbox)
        .where(
            EmailOutbox.user_id == user.id,
            EmailOutbox.kind == CONFIRM_KIND,
            EmailOutbox.created_at > since,
        )
    )
    return int(res.scalar_one())


@router.post("/confirm/send", status_code=status.HTTP_202_ACCEPTED)
@auth_limiter.limit(_AUTH_RATE_LIMIT)
async def confirm_send(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, bool]:
    """Send again: at most 1 a minute and 5 a day (the sign-up mail counts)."""
    if user.email_verified_at is not None:
        raise _error(status.HTTP_409_CONFLICT, "already_confirmed")
    now = datetime.now(tz=UTC)
    if await _sent_since(db, user, now - timedelta(minutes=1)) >= 1:
        raise _error(status.HTTP_429_TOO_MANY_REQUESTS, "confirm_send_limit")
    if await _sent_since(db, user, now - timedelta(hours=24)) >= 5:
        raise _error(status.HTTP_429_TOO_MANY_REQUESTS, "confirm_send_limit")
    await send_confirm(db, user, now)
    return {"queued": True}


@unsubscribe_router.post("/unsubscribe")
@auth_limiter.limit(_AUTH_RATE_LIMIT)
async def unsubscribe(
    request: Request,
    u: str = Query(""),
    t: str = Query(""),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, bool]:
    """Turn the weekly round-up off, no sign-in: the mail app's one-click button (RFC 8058,
    body `List-Unsubscribe=One-Click`, ignored) or the email's link. The same answer
    whether it was on or already off; Profile turns it back on."""
    try:
        user_id = uuid.UUID(u)
    except ValueError:
        raise _error(status.HTTP_400_BAD_REQUEST, "token_invalid") from None
    if not check_unsubscribe(user_id, t):
        raise _error(status.HTTP_400_BAD_REQUEST, "token_invalid")
    user = await db.get(User, user_id)
    if user is not None:
        user.notify_roundup = False
    return {"unsubscribed": True}
