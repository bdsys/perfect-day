"""Single-use link tokens for confirming an address, resetting a password (row 127) or
restoring a deleted account (row 49).

Only `hash_token(raw)` is stored. The raw token lives in the emailed link alone.
"""

from __future__ import annotations

import re
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Literal
from urllib.parse import quote

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import lock_user
from app.core.config import get_settings
from app.core.security import hash_token
from app.models import EmailToken, User
from app.services.email import outbox, templates

Purpose = Literal["confirm", "reset", "restore"]

# Where the confirm page may send someone afterwards (rulings R14, R19): an invite only.
_INVITE_NEXT = re.compile(r"/invite/[A-Za-z0-9_-]+")


def invite_next(raw: str | None) -> str | None:
    """*raw* if it is an invite path, else None: anything else is ignored, not an error."""
    return raw if raw is not None and _INVITE_NEXT.fullmatch(raw) else None


# A restore link has none here: it lasts exactly as long as the account's grace period.
LIFETIME: dict[str, timedelta] = {
    "confirm": timedelta(days=7),
    "reset": timedelta(hours=1),
}


async def void_tokens(
    db: AsyncSession, user_id: uuid.UUID, purpose: Purpose, now: datetime
) -> None:
    """Every unused token of this purpose stops working."""
    await db.execute(
        update(EmailToken)
        .where(
            EmailToken.user_id == user_id,
            EmailToken.purpose == purpose,
            EmailToken.used_at.is_(None),
        )
        .values(used_at=now)
    )


async def issue_token(
    db: AsyncSession,
    user: User,
    purpose: Purpose,
    now: datetime,
    *,
    expires_at: datetime | None = None,
    keep_older: bool = False,
) -> str:
    """A new token for *user*, for LIFETIME[purpose] unless *expires_at* says otherwise.
    Their older unused tokens of this purpose stop working, unless *keep_older*."""
    if not keep_older:
        await void_tokens(db, user.id, purpose, now)
    raw = secrets.token_urlsafe(32)
    db.add(
        EmailToken(
            user_id=user.id,
            purpose=purpose,
            token_hash=hash_token(raw),
            expires_at=expires_at or now + LIFETIME[purpose],
        )
    )
    await db.flush()
    return raw


async def consume_token(
    db: AsyncSession, raw: str, purpose: Purpose, now: datetime
) -> User | None:
    """Use up *raw* and return its user; None if unknown, wrong purpose, used or expired.

    The row is locked, so two requests with the same token cannot both succeed. So is the
    account, first (lock_user has the order): callers sign its sessions out.
    """
    user_id = await db.scalar(
        select(EmailToken.user_id).where(
            EmailToken.token_hash == hash_token(raw), EmailToken.purpose == purpose
        )
    )
    user = await lock_user(db, user_id) if user_id is not None else None
    row = (
        await db.execute(
            select(EmailToken)
            .where(EmailToken.token_hash == hash_token(raw), EmailToken.purpose == purpose)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if row is None or row.used_at is not None or row.expires_at <= now:
        return None
    row.used_at = now
    return user


async def send_confirm(
    db: AsyncSession, user: User, now: datetime, next_path: str | None = None
) -> None:
    """Queue the confirm-your-email message with a fresh link.

    *next_path* (already checked by the caller) is where the confirm page goes afterwards.
    """
    raw = await issue_token(db, user, "confirm", now)
    link = f"{get_settings().web_base_url.rstrip('/')}/confirm/{raw}"
    if next_path:
        link += "?next=" + quote(next_path, safe="")
    await outbox.enqueue(
        db,
        user_id=user.id,
        to=user.email,
        kind="confirm_email",
        rendered=templates.confirm_email(link),
    )
