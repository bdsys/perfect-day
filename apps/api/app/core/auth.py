from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.agreement import latest_version, missed_changes, must_agree
from app.core.database import get_db
from app.core.errors import WordedError
from app.core.security import InvalidToken, decode_access_token
from app.models import User

_bearer = HTTPBearer(auto_error=False)

DeletionState = Literal["active", "pending", "blocked"]


def deletion_state(user: User, now: datetime | None = None) -> DeletionState:
    """Where the account stands in deletion. The one definition every check uses.

    - active: never deleted (both columns null).
    - pending: deleted by its owner, inside the grace window (both set, deadline in the
      future). The owner may log in and restore; everything else answers 403.
    - blocked: anything else. Deleted in the admin panel, which its owner can't undo; no
      deadline; or a deadline at or before now: the hourly job may already have run.
    """
    if user.deleted_at is None and user.hard_delete_after is None:
        return "active"
    now = now or datetime.now(tz=UTC)
    if (
        user.deleted_at is not None
        and not user.deleted_by_admin
        and user.hard_delete_after is not None
        and user.hard_delete_after > now
    ):
        return "pending"
    return "blocked"


async def lock_user(db: AsyncSession, user_id: uuid.UUID) -> User | None:
    """The account as it is now, its row held until the commit.

    Whatever hands out a session (sign-in, refresh) and whatever ends them all (a reset,
    a Google claim, "Sign out of all devices", account deletion) takes this lock, so one
    waits for the other and no session slips past. Lock order: the user row first, then
    its refresh_tokens, email_tokens and outbox rows. FOR NO KEY UPDATE, so rows being
    inserted that point at the account don't wait.
    """
    return (
        await db.execute(
            select(User)
            .where(User.id == user_id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


def end_sessions(user: User) -> None:
    """Refuse every access token handed out so far: raise the session version they carry.
    Callers hold `lock_user` and also revoke the refresh tokens; tokens issued after this,
    in the same request, carry the new version."""
    user.session_version += 1


def account_unavailable() -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="account_unavailable")


async def _user_from_token(
    credentials: HTTPAuthorizationCredentials | None, db: AsyncSession
) -> User:
    if credentials is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unauthorized")

    try:
        payload = decode_access_token(credentials.credentials)
    except InvalidToken:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unauthorized")

    if payload.get("type") != "access":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unauthorized")

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unauthorized")

    result = await db.execute(select(User).where(User.id == uuid.UUID(user_id)))
    user = result.scalar_one_or_none()

    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unauthorized")
    # Signed out everywhere (a reset, a Google claim, "Sign out of all devices") since
    # this token was handed out. A token from before versions existed counts as 0.
    if payload.get("sv", 0) != user.session_version:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unauthorized")
    return user


async def get_current_user_before_agreeing(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> User:
    """The signed-in account, whether or not it has accepted the current terms (row 133).

    Only for what someone needs who has not, or will not: the Profile page (with signing
    out, deleting the account and disconnecting Google), the plan and Contact. Everything
    else uses `get_current_user`; test_agreement_routes.py lists both.
    """
    user = await _user_from_token(credentials, db)

    state = deletion_state(user)
    if state == "blocked":
        raise account_unavailable()
    if state == "pending":
        # 403, not 401: the web app must not take it for an expired session and
        # loop through refresh. It shows the restore screen instead.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="account_pending_deletion"
        )

    # Cache user on request.state for rate limiter key
    request.state.user = user
    return user


def agreement_required(user: User) -> WordedError:
    """The refusal carries what the agreement screen shows, so an open tab needs no second
    question. The sentence is for a tab from before row 133, which can't show the screen."""
    return WordedError(
        status.HTTP_403_FORBIDDEN,
        "agreement_required",
        "Before you go on, there’s something to agree to. Reload this page to see it. "
        "If you were writing something here, copy it first.",
        {"version": latest_version(), "changes": [c.text for c in missed_changes(user)]},
    )


async def get_current_user(user: User = Depends(get_current_user_before_agreeing)) -> User:
    """The signed-in account, which has accepted the current terms (row 133)."""
    if must_agree(user):
        raise agreement_required(user)
    return user


async def get_current_user_within_grace(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> User:
    """Like get_current_user_before_agreeing but also lets an account pending deletion through.

    Used only by GET /v1/auth/me, POST /v1/auth/ai-agreement and POST
    /v1/auth/account/restore, so the owner can see the deadline and undo the deletion.
    Blocked accounts (admin CLI, or past the deadline) are refused here too.
    """
    user = await _user_from_token(credentials, db)
    if deletion_state(user) == "blocked":
        raise account_unavailable()
    request.state.user = user
    return user


async def get_current_admin(user: User = Depends(get_current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="forbidden")
    return user


async def require_reauth(
    request: Request,
    user: User = Depends(get_current_user),
) -> None:
    """Check that the caller re-authenticated within 15 min. For destructive admin ops."""
    from app.core.dependencies import get_redis

    key = f"reauth:{user.id}:{request.headers.get('X-Session-ID', '')}"
    if not await get_redis().exists(key):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="reauth_required")
