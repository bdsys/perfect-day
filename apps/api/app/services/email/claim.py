"""Someone just proved they own an account's address (row 127, ruling R15).

A Google sign-in that takes over an unconfirmed password account, and a password reset,
both end in `claim_account`. Whatever a claim must undo lives here and nowhere else.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import end_sessions
from app.models import EmailToken, RefreshToken, User


async def claim_account(db: AsyncSession, user: User, now: datetime) -> None:
    """Sign every session out (refresh tokens and, through the session version, access
    tokens), void every unused confirm or reset link, confirm the address.

    The caller holds `lock_user`, sets the new way in (a password, a Google identity) and
    issues new tokens. Without the lock, a sign-in or refresh not yet saved is missed.
    """
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    # A link someone else asked for must not work afterwards.
    await db.execute(
        update(EmailToken)
        .where(EmailToken.user_id == user.id, EmailToken.used_at.is_(None))
        .values(used_at=now)
    )
    end_sessions(user)
    if user.email_verified_at is None:
        user.email_verified_at = now
