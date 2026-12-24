"""Deletes sign-in sessions (refresh tokens) a week after they expire (tracker row 135).

Nothing else deletes them, so every sign-in left a row for good; the real-visitor check
signs in about 190 times a day. Only expired rows go: a revoked row that hasn't expired yet
is what lets a reused token be caught (`/v1/auth/refresh`), so it stays until it expires.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import RefreshToken


async def delete_expired_sessions(db: AsyncSession, now: datetime, grace_days: int = 7) -> int:
    """Returns the sessions deleted. Does not commit."""
    result = await db.execute(
        delete(RefreshToken).where(RefreshToken.expires_at < now - timedelta(days=grace_days))
    )
    return result.rowcount  # type: ignore[attr-defined]
