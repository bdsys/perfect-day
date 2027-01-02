"""Confirm your email, password reset, and the round-up's one-click unsubscribe (row 127)."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, EmailStr, field_validator
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import deletion_state, get_current_user_before_agreeing, lock_user
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import hash_password
from app.core.text import InputModel
from app.middleware.rate_limit import auth_limiter
from app.models import User
from app.routers.v1.auth import TokenResponse, _issue_tokens, check_new_password
from app.services import account_restore
from app.services.email import outbox, templates
from app.services.email.claim import claim_account
from app.services.email.roundup import check_unsubscribe
from app.services.email.tokens import consume_token, invite_next, issue_token, send_confirm

log = structlog.get_logger()
router = APIRouter(prefix="/auth/email", tags=["email"])
password_router = APIRouter(prefix="/auth/password", tags=["email"])
# Signed-out links from inside an email, outside /auth.
unsubscribe_router = APIRouter(prefix="/email", tags=["email"])

_AUTH_RATE_LIMIT = get_settings().rate_limit_auth
CONFIRM_KIND = "confirm_email"
# The Google-only answer is a reset email too: one kind, one count per address.
RESET_KIND = "password_reset"
RESETS_PER_HOUR = 3
# Every answer to Forgot password takes this many seconds: well over what the slowest does.
FORGOT_TAKES = 0.3


class ConfirmRequest(InputModel):
    token: str


class ConfirmResponse(BaseModel):
    email_verified: bool


class ConfirmSendRequest(InputModel):
    next: str | None = None


class ForgotRequest(InputModel):
    email: EmailStr


class ResetRequest(InputModel):
    token: str
    password: str

    @field_validator("password")
    @classmethod
    def password_rules(cls, v: str) -> str:
        return check_new_password(v)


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


@router.post("/confirm/send", status_code=status.HTTP_202_ACCEPTED)
@auth_limiter.limit(_AUTH_RATE_LIMIT)
async def confirm_send(
    request: Request,
    body: ConfirmSendRequest | None = None,
    user: User = Depends(get_current_user_before_agreeing),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, bool]:
    """Send again: at most 1 a minute and 5 a day (the sign-up mail counts).

    `next` brings an invitee back to the invite after confirming; anything but an
    invite path is ignored.
    """
    # Counting and sending are one step per person: requests at once wait here (lock_user).
    await db.refresh(user, with_for_update={"key_share": True})
    if user.email_verified_at is not None:
        raise _error(status.HTTP_409_CONFLICT, "already_confirmed")
    now = datetime.now(tz=UTC)
    if await outbox.queued_since(db, user.id, CONFIRM_KIND, now - timedelta(minutes=1)) >= 1:
        raise _error(status.HTTP_429_TOO_MANY_REQUESTS, "confirm_send_limit")
    if await outbox.queued_since(db, user.id, CONFIRM_KIND, now - timedelta(hours=24)) >= 5:
        raise _error(status.HTTP_429_TOO_MANY_REQUESTS, "confirm_send_limit")
    next_path = invite_next(body.next if body is not None else None)
    await send_confirm(db, user, now, next_path=next_path)
    return {"queued": True}


def _may_reset(user: User, now: datetime) -> bool:
    """Accounts pending deletion or blocked get no reset; nor does an admin account,
    which signs in only to the home-network admin panel (row 62)."""
    return not user.is_admin and deletion_state(user, now) == "active"


async def _same_time_for_everyone() -> AsyncGenerator[None]:
    """Finding an account and saving an email takes a little longer than finding nothing.
    The rest of FORGOT_TAKES is waited out here, so that doesn't show.

    Declared before the database, so it ends after the commit: nothing is held meanwhile.
    """
    started = time.monotonic()
    yield
    await asyncio.sleep(max(0.0, started + FORGOT_TAKES - time.monotonic()))


@password_router.post("/forgot", status_code=status.HTTP_202_ACCEPTED)
@auth_limiter.limit(_AUTH_RATE_LIMIT)
async def forgot(
    request: Request,
    body: ForgotRequest,
    _: None = Depends(_same_time_for_everyone, scope="function"),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, bool]:
    """Always the same answer, so it never tells whether the address has an account.

    A password account gets a reset link; a Google-only account an email saying it
    signs in with Google; one its owner deleted, inside its 7 days, the link that restores
    it; no account, nothing. At most 3 an hour per account.
    """
    email = body.email.lower()
    # Counting and sending are one step per address. The lock is on the address, not the
    # account, so requests for an unknown address wait for each other exactly as long.
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('forgot:' || :email))"), {"email": email}
    )
    now = datetime.now(tz=UTC)
    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    # Not an account past its deadline: erasing one can hold it for a while.
    if user is not None and deletion_state(user, now) != "blocked":
        # A claim, a deletion or a restore crossing this one ends first, so its "void every
        # link" misses none, and the email is the right one for the account as it is now.
        user = await lock_user(db, user.id)
    if user is not None and deletion_state(user, now) == "pending":
        await account_restore.email_link_again(db, user, now, RESET_KIND, RESETS_PER_HOUR)
    elif (
        user is not None
        and _may_reset(user, now)
        and await outbox.queued_since(db, user.id, RESET_KIND, now - timedelta(hours=1))
        < RESETS_PER_HOUR
    ):
        base = get_settings().web_base_url.rstrip("/")
        if user.password_hash is None:
            rendered = templates.google_only(f"{base}/login")
        else:
            raw = await issue_token(db, user, "reset", now)
            rendered = templates.password_reset(f"{base}/reset/{raw}")
        await outbox.enqueue(db, user_id=user.id, to=user.email, kind=RESET_KIND, rendered=rendered)
    return {"accepted": True}


@password_router.post("/reset", response_model=TokenResponse)
@auth_limiter.limit(_AUTH_RATE_LIMIT)
async def reset(
    request: Request,
    body: ResetRequest,
    response: Response,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> TokenResponse:
    """Works signed out: the link proves the address. Sets the new password, signs every
    other session out, confirms the email, and signs this browser in."""
    now = datetime.now(tz=UTC)
    user = await consume_token(db, body.token, "reset", now)
    # A 400 rolls the request back, so a refused link is not used up.
    if user is None or user.password_hash is None or not _may_reset(user, now):
        raise _error(status.HTTP_400_BAD_REQUEST, "token_invalid")
    user.password_hash = hash_password(body.password)
    await claim_account(db, user, now)
    log.info("password_reset", user_id=str(user.id))
    return await _issue_tokens(
        user, response, db, device_hint=request.headers.get("User-Agent", "")[:200]
    )


@unsubscribe_router.post("/unsubscribe")
@auth_limiter.limit(_AUTH_RATE_LIMIT)
async def unsubscribe(
    request: Request,
    u: str = Query(""),
    t: str = Query(""),
    k: str = Query(""),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, bool]:
    """Turn one kind of email off, no sign-in (*k*: "share", or none for the round-up): the mail app's one-click button (RFC 8058,
    body `List-Unsubscribe=One-Click`, ignored) or the email's link. The same answer
    whether it was on or already off; Profile turns it back on."""
    try:
        user_id = uuid.UUID(u)
    except ValueError:
        raise _error(status.HTTP_400_BAD_REQUEST, "token_invalid") from None
    if k not in ("", "share") or not check_unsubscribe(user_id, t):
        raise _error(status.HTTP_400_BAD_REQUEST, "token_invalid")
    user = await db.get(User, user_id)
    if user is not None and k == "share":
        user.notify_self_share = False
    elif user is not None:
        user.notify_roundup = False
    return {"unsubscribed": True}


@unsubscribe_router.get("/unsubscribe")
@auth_limiter.limit(_AUTH_RATE_LIMIT)
async def unsubscribe_page(
    request: Request, u: str = "", t: str = "", k: str = ""
) -> RedirectResponse:
    """The List-Unsubscribe URL opened in a browser: changes nothing (a link scanner's GET
    must not turn anything off) and sends the person to the page that asks first.
    The access log redacts this query too (app.core.redact)."""
    web = get_settings().web_base_url.rstrip("/")
    query = urlencode({"u": u, "t": t, **({"k": k} if k else {})})
    return RedirectResponse(f"{web}/unsubscribe?{query}", status_code=status.HTTP_303_SEE_OTHER)
