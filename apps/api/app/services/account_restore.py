"""Undoing an account's deletion inside its 7 days (rows 29, 49).

Two ways in: signing in and pressing Restore, or the link emailed when the account was
deleted. Both end in `_undo_deletion`. The link proves only the address: it restores and
signs nobody in.

Every path locks the user row before its email_tokens rows, as deleting does.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import account_unavailable, deletion_state, end_sessions
from app.core.config import get_settings
from app.core.security import hash_token
from app.models import Diary, EmailToken, User
from app.services.email import outbox, templates
from app.services.email.roundup import zone_for
from app.services.email.tokens import consume_token, issue_token, void_tokens

log = structlog.get_logger()

# Deleting and restoring over and over must not use up the day's 100 emails.
EMAILS_PER_DAY = 3


async def _lock_user(db: AsyncSession, user_id: uuid.UUID) -> User | None:
    """The account as it is now, its row held until the commit. The hourly hard delete
    takes the same lock, so a restore lands before the deadline or is refused (row 54)."""
    return (
        await db.execute(
            select(User)
            .where(User.id == user_id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def _undo_deletion(db: AsyncSession, user: User, now: datetime) -> None:
    user.deleted_at = None
    user.hard_delete_after = None
    # Restoring means nothing changes: any hand-over choice goes with the deletion.
    await db.execute(
        update(Diary).where(Diary.owner_user_id == user.id).values(handover_to_user_id=None)
    )
    # A link from this deletion must not undo a later one, sent or still waiting to go.
    await void_tokens(db, user.id, "restore", now)
    await outbox.skip_waiting(db, user.id, outbox.RESTORE)


async def restore_signed_in(db: AsyncSession, user_id: uuid.UUID) -> None:
    """Restore for the account's signed-in owner; 401 once the deadline has passed."""
    user = await _lock_user(db, user_id)
    now = datetime.now(tz=UTC)
    if user is None or deletion_state(user, now) == "blocked":
        raise account_unavailable()
    await _undo_deletion(db, user, now)


async def restore_by_link(db: AsyncSession, raw: str) -> bool:
    """Restore the account the emailed link *raw* is for. False if the link is unknown,
    used or expired, or the account is no longer waiting to be deleted."""
    user_id = await db.scalar(
        select(EmailToken.user_id).where(
            EmailToken.token_hash == hash_token(raw), EmailToken.purpose == "restore"
        )
    )
    if user_id is None:
        return False
    user = await _lock_user(db, user_id)
    now = datetime.now(tz=UTC)
    if user is None or user.is_admin or deletion_state(user, now) != "pending":
        return False
    if await consume_token(db, raw, "restore", now) is None:
        return False
    await _undo_deletion(db, user, now)
    # Access tokens from before the deletion last up to 15 minutes: without this, a quick
    # restore would bring them back to life. The person signs in again instead.
    end_sessions(user)
    log.info("account_restored_by_link", user_id=str(user.id))
    return True


async def email_restore_link(db: AsyncSession, user: User, now: datetime) -> bool:
    """Queue the restore link for an account just marked deleted. False when none goes.

    Never to an unconfirmed address: it may be a stranger's, and the link would let them
    undo the owner's deletion. That owner still restores by signing in.
    """
    deadline = user.hard_delete_after
    if deadline is None or user.is_admin or user.email_verified_at is None:
        return False
    recent = await outbox.queued_since(db, user.id, outbox.RESTORE, now - timedelta(hours=24))
    if recent >= EMAILS_PER_DAY:
        return False
    raw = await issue_token(db, user, "restore", now, expires_at=deadline)
    link = f"{get_settings().web_base_url.rstrip('/')}/restore/{raw}"
    when = templates.moment(deadline.astimezone(await zone_for(db, user)))
    await outbox.enqueue(
        db,
        user_id=user.id,
        to=user.email,
        kind=outbox.RESTORE,
        rendered=templates.account_restore(link, when),
    )
    return True
