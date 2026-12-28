from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

import structlog
from fastapi import APIRouter, Body, Cookie, Depends, HTTPException, Request, Response, status
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token
from opentelemetry import trace
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.agreement import BEFORE_NUMBERS, latest_version
from app.core.ai_agreement import AI_TERMS_VERSION
from app.core.auth import (
    account_unavailable,
    deletion_state,
    end_sessions,
    get_current_user_before_agreeing,
    get_current_user_within_grace,
    lock_user,
)
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_token,
    verify_password,
)
from app.core.text import InputModel
from app.middleware.rate_limit import auth_limiter
from app.models import (
    Diary,
    DiaryPermission,
    NotificationPreferences,
    OAuthToken,
    RefreshToken,
    SocialIdentity,
    User,
)
from app.services import account_restore, ai_catch_up
from app.services.agreement import accept, keep_acceptance
from app.services.email.claim import claim_account
from app.services.email.tokens import invite_next, send_confirm
from app.services.google_revoke import revoke_and_forget_google
from app.services.plan_view import MyPlanOut, my_plan_out
from app.services.profile import UserProfile, build_profile, recently_restored
from app.services.sharing import person_name

log = structlog.get_logger()
router = APIRouter(prefix="/auth", tags=["auth"])

REFRESH_COOKIE = "refresh_token"
GRACE_SECONDS = 30  # reuse grace window for rotation
_AUTH_RATE_LIMIT = get_settings().rate_limit_auth


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


def check_new_password(v: str) -> str:
    """The rule for any password a person chooses: sign-up and reset."""
    if len(v) < 8:
        raise ValueError("password must be at least 8 characters")
    return v


class RegisterRequest(InputModel):
    email: EmailStr
    password: str
    display_name: str | None = None
    # Signing up from an invite: the confirm email's link returns there (R19). Anything
    # but an invite path is ignored, as at /auth/email/confirm/send.
    next: str | None = None
    # Row 112: email sign-up requires the agreement to the AI; anything but true is 422.
    ai_agreement: Literal[True]

    @field_validator("password")
    @classmethod
    def password_min_length(cls, v: str) -> str:
        return check_new_password(v)


class LoginRequest(InputModel):
    email: EmailStr
    password: str


class GoogleLoginRequest(InputModel):
    id_token: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _issue_tokens(
    user: User,
    response: Response,
    db: AsyncSession,
    device_hint: str | None = None,
) -> TokenResponse:
    settings = get_settings()
    access = create_access_token(user.id, is_admin=user.is_admin, session_version=user.session_version)
    raw, token_hash = generate_refresh_token()
    family_id = uuid.uuid4()

    rt = RefreshToken(
        user_id=user.id,
        token_hash=token_hash,
        family_id=family_id,
        device_hint=device_hint,
        expires_at=datetime.now(tz=UTC) + timedelta(days=settings.refresh_token_expire_days),
    )
    db.add(rt)
    await db.flush()

    _set_refresh_cookie(response, raw, settings.refresh_token_expire_days)
    return TokenResponse(access_token=access)


def _set_refresh_cookie(response: Response, raw_token: str, expire_days: int) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE,
        value=raw_token,
        httponly=True,
        samesite="strict",
        secure=True,
        max_age=expire_days * 86400,
        path="/v1/auth",
    )


# ---------------------------------------------------------------------------
# Register
# ---------------------------------------------------------------------------


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
@auth_limiter.limit(_AUTH_RATE_LIMIT)
async def register(
    request: Request,
    body: RegisterRequest,
    response: Response,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> TokenResponse:
    existing = await db.execute(select(User).where(User.email == body.email))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="email_taken")

    now = datetime.now(tz=UTC)
    user = User(
        email=body.email.lower(),
        password_hash=hash_password(body.password),
        display_name=body.display_name,
        ai_agreed_at=now,
        ai_agreement_version=AI_TERMS_VERSION,
        agreed_change=latest_version(),
    )
    db.add(user)
    await db.flush()
    keep_acceptance(db, user, latest_version(), AI_TERMS_VERSION, now)

    # Create default notification preferences
    db.add(NotificationPreferences(user_id=user.id))
    await send_confirm(db, user, datetime.now(tz=UTC), next_path=invite_next(body.next))

    return await _issue_tokens(
        user, response, db, device_hint=request.headers.get("User-Agent", "")[:200]
    )


# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------


class SignInNoticeOut(BaseModel):
    recently_restored: bool


@router.get("/sign-in-notice", response_model=SignInNoticeOut)
async def sign_in_notice(db: AsyncSession = Depends(get_db, scope="function")) -> SignInNoticeOut:
    """What the sign-in page tells everyone, whoever they are (Andrew, 2026-12-27)."""
    return SignInNoticeOut(recently_restored=await recently_restored(db))


@router.post("/login", response_model=TokenResponse)
@auth_limiter.limit(_AUTH_RATE_LIMIT)
async def login(
    request: Request,
    body: LoginRequest,
    response: Response,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> TokenResponse:
    result = await db.execute(select(User).where(User.email == body.email.lower()))
    user = result.scalar_one_or_none()

    if (
        user is None
        or user.password_hash is None
        or not verify_password(body.password, user.password_hash)
        # Admin accounts sign in only to the home-network admin panel (row 62), so the
        # panel's password can't be guessed here. Same answer as a wrong password.
        or user.is_admin
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid_credentials")

    # An account pending deletion may log in: that is how its owner restores it (C-14).
    if deletion_state(user) == "blocked":
        raise account_unavailable()

    # Checking the password takes a while: a reset or a Google claim may have replaced it
    # meanwhile. Not locked until here, so a wrong password never holds the account.
    checked_hash = user.password_hash
    user = await lock_user(db, user.id)
    if user is None or user.password_hash != checked_hash or user.is_admin:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid_credentials")
    if deletion_state(user) == "blocked":
        raise account_unavailable()

    return await _issue_tokens(
        user, response, db, device_hint=request.headers.get("User-Agent", "")[:200]
    )


# ---------------------------------------------------------------------------
# Google social login
# ---------------------------------------------------------------------------


def _google_takes_over(user: User, google_email_verified: object) -> bool:
    """Google proved the address and the password account never did (rows 98, 127).

    A confirmed account, an admin (the admin panel only, row 62) and a blocked account
    keep today's `link_required`.
    """
    return (
        google_email_verified is True
        and user.email_verified_at is None
        and user.password_hash is not None
        and not user.is_admin
        and deletion_state(user) != "blocked"
    )


async def _take_over_unconfirmed(db: AsyncSession, user: User, provider_user_id: str) -> None:
    """Give the account to the Google sign-in: no password, every session and link ended."""
    user.password_hash = None
    await claim_account(db, user, datetime.now(tz=UTC))
    db.add(SocialIdentity(user_id=user.id, provider="google", provider_user_id=provider_user_id))
    await db.flush()
    log.info("google_took_over_unconfirmed_account", user_id=str(user.id))


_tracer = trace.get_tracer(__name__)


def _check_google_token(token: str, client_id: str) -> dict:
    """Google's own check of a sign-in token. `requests` is not instrumented, so it gets a
    span of its own; no attribute but the host it calls."""
    with _tracer.start_as_current_span(
        "Google sign-in check",
        kind=trace.SpanKind.CLIENT,
        attributes={"server.address": "www.googleapis.com"},
    ):
        return google_id_token.verify_oauth2_token(token, google_requests.Request(), client_id)


@router.post("/social/google", response_model=TokenResponse)
async def social_google(
    body: GoogleLoginRequest,
    response: Response,
    request: Request,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> TokenResponse:
    settings = get_settings()
    try:
        # In a worker thread: google-auth fetches Google's keys with a blocking call, which
        # on the event loop held every other request for as long as Google took (12-23).
        # The thread keeps the request's trace context, so the span below is its child.
        id_info = await asyncio.to_thread(
            _check_google_token, body.id_token, settings.google_client_id
        )
    except Exception:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid_google_token")

    provider_user_id = id_info["sub"]
    email = id_info.get("email", "").lower()
    email_verified = id_info.get("email_verified", False)

    # Check existing social identity
    identity_query = select(SocialIdentity).where(
        SocialIdentity.provider == "google",
        SocialIdentity.provider_user_id == provider_user_id,
    )
    identity = (await db.execute(identity_query)).scalar_one_or_none()
    if identity is None:
        # First sign-in with this Google account. A second one at the same moment (a double
        # tap, two tabs) waits here, then finds the identity the first one made. Taken
        # before any row lock, and only here, so it can't deadlock.
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('google_sub:' || :sub))"),
            {"sub": provider_user_id},
        )
        identity = (await db.execute(identity_query)).scalar_one_or_none()

    if identity is not None:
        user = await lock_user(db, identity.user_id)
        if user is None or deletion_state(user) == "blocked":
            raise account_unavailable()
        if user.is_admin:  # admin accounts: the admin panel only (row 62)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid_credentials"
            )
        return await _issue_tokens(
            user, response, db, device_hint=request.headers.get("User-Agent", "")[:200]
        )

    # Check if email already exists on a different account → require explicit link
    if email:
        existing_result = await db.execute(select(User).where(User.email == email))
        existing_user = existing_result.scalar_one_or_none()
        if existing_user is not None:
            if _google_takes_over(existing_user, email_verified):
                # Asked again under the lock: a reset may have confirmed it meanwhile.
                existing_user = await lock_user(db, existing_user.id)
                if existing_user is None:
                    raise account_unavailable()
            if not _google_takes_over(existing_user, email_verified):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="link_required",
                )
            await _take_over_unconfirmed(db, existing_user, provider_user_id)
            return await _issue_tokens(
                existing_user, response, db, device_hint=request.headers.get("User-Agent", "")[:200]
            )

    # New user
    user = User(
        email=email,
        display_name=id_info.get("name"),
        email_verified_at=datetime.now(tz=UTC) if email_verified else None,
    )
    db.add(user)
    await db.flush()

    db.add(
        SocialIdentity(
            user_id=user.id,
            provider="google",
            provider_user_id=provider_user_id,
        )
    )
    db.add(NotificationPreferences(user_id=user.id))

    return await _issue_tokens(
        user, response, db, device_hint=request.headers.get("User-Agent", "")[:200]
    )


# ---------------------------------------------------------------------------
# Refresh
# ---------------------------------------------------------------------------


async def _successor_never_used(db: AsyncSession, rt: RefreshToken) -> bool:
    """Was this revoked token the last one of its family to be used?

    Then nobody has used the one it was exchanged for, most likely because the answer was
    lost on the way. A token taken back unused (see `refresh`) carries the same
    `revoked_at` as the older token presented in its place, so of equal times the oldest
    token is the one that was used.
    """
    last_used = await db.scalar(
        select(RefreshToken.id)
        .where(RefreshToken.family_id == rt.family_id, RefreshToken.revoked_at.is_not(None))
        .order_by(RefreshToken.revoked_at.desc(), RefreshToken.created_at)
        .limit(1)
    )
    return last_used == rt.id


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    request: Request,
    response: Response,
    refresh_token: str | None = Cookie(default=None, alias=REFRESH_COOKIE),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> TokenResponse:
    # Origin check for CSRF defence-in-depth
    origin = request.headers.get("origin", "")
    allowed = {
        "https://perfectday.andrewlass.com",
        "https://perfectday-api.andrewlass.com",
        "http://localhost:3000",
    }
    if origin and origin not in allowed:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="forbidden_origin")

    if not refresh_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unauthorized")

    token_hash = hash_token(refresh_token)
    # The account first (lock_user has the order): a claim that signs everyone out must
    # not miss the successor token made below.
    owner_id = await db.scalar(
        select(RefreshToken.user_id).where(RefreshToken.token_hash == token_hash)
    )
    user = await lock_user(db, owner_id) if owner_id is not None else None
    # Lock the row: a concurrent refresh with the same cookie waits here, then sees
    # revoked_at set and takes the grace path instead of forking the family (TR-29).
    result = await db.execute(
        select(RefreshToken).where(RefreshToken.token_hash == token_hash).with_for_update()
    )
    rt = result.scalar_one_or_none()

    if rt is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unauthorized")

    now = datetime.now(tz=UTC)

    # Expired
    if rt.expires_at.replace(tzinfo=UTC) < now:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="token_expired")

    # Revoked: a second request at the same moment, a lost answer, or theft
    if rt.revoked_at is not None:
        # The family's one live token, if it was not signed out meanwhile
        successor = (
            await db.execute(
                select(RefreshToken).where(
                    RefreshToken.family_id == rt.family_id,
                    RefreshToken.revoked_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        revoked_age = (now - rt.revoked_at.replace(tzinfo=UTC)).total_seconds()
        if successor is not None and revoked_age <= GRACE_SECONDS:
            # Within the grace window: an access token only, no new cookie
            if user is None or user.is_admin:  # admin: the admin panel only (row 62)
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unauthorized")
            if deletion_state(user) == "blocked":
                raise account_unavailable()
            access = create_access_token(
                user.id, is_admin=user.is_admin, session_version=user.session_version
            )
            return TokenResponse(access_token=access)

        if successor is None or not await _successor_never_used(db, rt):
            # Reuse — revoke entire family (theft signal)
            await db.execute(
                update(RefreshToken)
                .where(RefreshToken.family_id == rt.family_id, RefreshToken.revoked_at.is_(None))
                .values(revoked_at=now)
            )
            # Commit before raising: get_db rolls the session back on any exception,
            # which would silently undo the revocation.
            await db.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="token_reuse_detected"
            )

        # The answer that carried the successor was lost: exchange this token again, below.
        # The successor is taken back with the same `revoked_at` this token gets there. If
        # someone does hold it, presenting it is reuse and ends the family.
        successor.revoked_at = now
        log.info("refresh_answer_was_lost", user_id=str(rt.user_id))

    settings = get_settings()
    # Rotate: revoke current, issue new
    rt.revoked_at = now
    if user is not None and user.is_admin:  # admin: the admin panel only (row 62)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unauthorized")
    if user is None or deletion_state(user) == "blocked":
        raise account_unavailable()

    access = create_access_token(user.id, is_admin=user.is_admin, session_version=user.session_version)
    raw, new_hash = generate_refresh_token()
    new_rt = RefreshToken(
        user_id=user.id,
        token_hash=new_hash,
        family_id=rt.family_id,
        device_hint=rt.device_hint,
        expires_at=now + timedelta(days=settings.refresh_token_expire_days),
    )
    db.add(new_rt)

    _set_refresh_cookie(response, raw, settings.refresh_token_expire_days)
    return TokenResponse(access_token=access)


# ---------------------------------------------------------------------------
# Logout
# ---------------------------------------------------------------------------


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    response: Response,
    refresh_token: str | None = Cookie(default=None, alias=REFRESH_COOKIE),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    if refresh_token:
        token_hash = hash_token(refresh_token)
        result = await db.execute(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
        rt = result.scalar_one_or_none()
        if rt is not None:
            # The whole family, not just this token: after a lost answer the browser holds
            # an old one, which would otherwise still be good for a new session.
            await lock_user(db, rt.user_id)
            await db.execute(
                update(RefreshToken)
                .where(RefreshToken.family_id == rt.family_id, RefreshToken.revoked_at.is_(None))
                .values(revoked_at=datetime.now(tz=UTC))
            )
    response.delete_cookie(REFRESH_COOKIE, path="/v1/auth")


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
async def logout_all(
    response: Response,
    user: User = Depends(get_current_user_before_agreeing),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    await db.refresh(user, with_for_update={"key_share": True})  # as lock_user
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(tz=UTC))
    )
    end_sessions(user)
    response.delete_cookie(REFRESH_COOKIE, path="/v1/auth")


# ---------------------------------------------------------------------------
# Me
# ---------------------------------------------------------------------------


@router.get("/me", response_model=UserProfile)
async def me(
    user: User = Depends(get_current_user_within_grace),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> UserProfile:
    return await build_profile(db, user)


class AgreeRequest(BaseModel):
    # The newest change the screen showed (`agreement_version` in the profile).
    version: int = Field(default=BEFORE_NUMBERS, ge=1)


@router.post("/ai-agreement", response_model=UserProfile)
async def agree(
    body: AgreeRequest | None = Body(default=None),
    user: User = Depends(get_current_user_within_grace),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> UserProfile:
    """Record the account's agreement to the terms, the privacy policy and the AI (rows 112
    and 133). Agreeing again keeps the first time, so a double click or a second tab changes
    nothing. Uses the grace dependency like /me, so an account pending deletion is never
    trapped behind it."""
    shown = body.version if body is not None else BEFORE_NUMBERS
    ai_opened = await accept(db, user.id, shown, datetime.now(tz=UTC))
    # Committed before any draft is queued: the worker must see the agreement.
    await db.commit()
    await db.refresh(user)
    if ai_opened:
        # Entries made while the AI had to wait have no draft; draft them now.
        # The agreement is saved whatever happens here.
        try:
            queued = await ai_catch_up.draft_skipped_entries(db, user.id)
            log.info("ai_agreement_catch_up", user_id=str(user.id), queued=queued)
        except Exception:
            log.exception("ai_agreement_catch_up_failed", user_id=str(user.id))
    return await build_profile(db, user)


@router.get("/me/plan", response_model=MyPlanOut)
async def my_plan(
    user: User = Depends(get_current_user_before_agreeing),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> MyPlanOut:
    return await my_plan_out(db, user)


# ---------------------------------------------------------------------------
# Account deletion
# ---------------------------------------------------------------------------


class AccountDeletionOut(BaseModel):
    deletion_scheduled_for: datetime
    # What was recorded, so the page can tell a request body lost on the way here.
    handovers: dict[uuid.UUID, uuid.UUID] = {}
    # Row 49: false when none was sent (an unconfirmed address), so the page doesn't say so.
    restore_link_emailed: bool = False


class AccountDeletionIn(BaseModel):
    handovers: dict[uuid.UUID, uuid.UUID] = {}


class HandoverMemberOut(BaseModel):
    user_id: uuid.UUID
    name: str


class HandoverOptionOut(BaseModel):
    diary_id: uuid.UUID
    diary_name: str
    members: list[HandoverMemberOut]


@router.get("/account/handover-options", response_model=list[HandoverOptionOut])
async def handover_options(
    user: User = Depends(get_current_user_before_agreeing),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[HandoverOptionOut]:
    """Owned live diaries that have at least one member whose account is active."""
    rows = (
        await db.execute(
            select(Diary, User)
            .join(DiaryPermission, DiaryPermission.diary_id == Diary.id)
            .join(User, User.id == DiaryPermission.user_id)
            .where(Diary.owner_user_id == user.id, Diary.deleted_at.is_(None))
            .order_by(Diary.name, Diary.id)
        )
    ).all()
    by_diary: dict[uuid.UUID, HandoverOptionOut] = {}
    for diary, member in rows:
        if deletion_state(member) != "active":
            continue
        option = by_diary.setdefault(
            diary.id, HandoverOptionOut(diary_id=diary.id, diary_name=diary.name, members=[])
        )
        option.members.append(HandoverMemberOut(user_id=member.id, name=person_name(member)))
    for option in by_diary.values():
        option.members.sort(key=lambda m: (m.name.casefold(), str(m.user_id)))
    return list(by_diary.values())


def _invalid_handover() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid_handover"
    )


@router.delete("/account", response_model=AccountDeletionOut)
async def delete_account(
    response: Response,
    body: AccountDeletionIn | None = Body(default=None),
    user: User = Depends(get_current_user_before_agreeing),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> AccountDeletionOut:
    # Row 55: lock the account first. A Google connect finishing in another tab takes
    # the same lock before saving its token, so either it saves first and the token is
    # found and revoked below, or it waits and then sees the account deleted.
    await db.execute(
        select(User)
        .where(User.id == user.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    handovers = body.handovers if body is not None else {}
    # Validate every pair before writing anything: the account stays untouched on a bad one.
    for diary_id, recipient_id in handovers.items():
        owned = (
            await db.execute(
                select(Diary.id).where(
                    Diary.id == diary_id,
                    Diary.owner_user_id == user.id,
                    Diary.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        recipient = (
            await db.execute(
                select(User)
                .join(DiaryPermission, DiaryPermission.user_id == User.id)
                .where(DiaryPermission.diary_id == diary_id, User.id == recipient_id)
            )
        ).scalar_one_or_none()
        if (
            recipient_id == user.id
            or owned is None
            or recipient is None
            or deletion_state(recipient) != "active"
        ):
            raise _invalid_handover()
    # The request is the whole choice: drop any older one, then record this one.
    await db.execute(
        update(Diary).where(Diary.owner_user_id == user.id).values(handover_to_user_id=None)
    )
    for diary_id, recipient_id in handovers.items():
        await db.execute(
            update(Diary)
            .where(Diary.id == diary_id, Diary.owner_user_id == user.id)
            .values(handover_to_user_id=recipient_id)
        )
    now = datetime.now(tz=UTC)
    deadline = now + timedelta(days=7)
    user.deleted_at = now
    user.hard_delete_after = deadline

    # Revoke all tokens immediately
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    # Revoke the grant at Google and forget the tokens. Restoring the account
    # inside the grace window then needs a Google reconnect.
    token = (
        await db.execute(
            select(OAuthToken).where(OAuthToken.user_id == user.id, OAuthToken.provider == "google")
        )
    ).scalar_one_or_none()
    if token is not None:
        await revoke_and_forget_google(db, token, user_id=user.id)
    emailed = await account_restore.email_restore_link(db, user, now)
    response.delete_cookie(REFRESH_COOKIE, path="/v1/auth")
    return AccountDeletionOut(
        deletion_scheduled_for=deadline,
        handovers=dict(handovers),
        restore_link_emailed=emailed,
    )


@router.post("/account/restore", status_code=status.HTTP_204_NO_CONTENT)
async def restore_account(
    user: User = Depends(get_current_user_within_grace),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    # The dependency refused blocked accounts, but the deadline may pass before this
    # runs (row 54), so the account is locked and checked again.
    await account_restore.restore_signed_in(db, user.id)


class RestoreLinkIn(InputModel):
    token: str


@router.post("/account/restore-link", status_code=status.HTTP_204_NO_CONTENT)
@auth_limiter.limit(_AUTH_RATE_LIMIT)
async def restore_account_by_link(
    request: Request,
    body: RestoreLinkIn,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    """Row 49: undo the deletion with the emailed link, signed out. POST only, because mail
    scanners open links. It signs nobody in: the person then signs in as usual."""
    if not await account_restore.restore_by_link(db, body.token):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "token_invalid"}
        )
