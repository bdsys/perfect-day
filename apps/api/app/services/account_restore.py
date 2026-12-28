"""Undoing an account's deletion inside its 7 days (rows 29, 49).

Two ways in: signing in and pressing Restore, or the link emailed when the account was
deleted, again the day before it is gone, and whenever its owner uses Forgot password. Both
end in `_undo_deletion`. A link proves only the address: it restores and signs nobody in.

Every path holds `lock_user`, as the hourly hard delete does, so a restore lands before
the deadline or is refused (row 54).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import account_unavailable, deletion_state, end_sessions, lock_user
from app.core.config import get_settings
from app.models import Diary, User
from app.services.email import outbox, templates
from app.services.email.roundup import zone_for
from app.services.email.tokens import consume_token, issue_token, void_tokens

log = structlog.get_logger()

# Deleting and restoring over and over must not use up the day's 100 emails.
EMAILS_PER_DAY = 3
# The second email goes this long before the deadline: the same time of day the person
# deleted the account, so not in the middle of their night.
LAST_CHANCE = timedelta(days=1)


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
    user = await lock_user(db, user_id)
    now = datetime.now(tz=UTC)
    if user is None or deletion_state(user, now) == "blocked":
        raise account_unavailable()
    await _undo_deletion(db, user, now)


async def restore_by_link(db: AsyncSession, raw: str) -> bool:
    """Restore the account the emailed link *raw* is for. False if the link is unknown,
    used or expired, or the account is no longer waiting to be deleted; the caller then
    rolls back."""
    user = await consume_token(db, raw, "restore", datetime.now(tz=UTC))
    now = datetime.now(tz=UTC)  # after any wait for the lock
    if user is None or user.is_admin or deletion_state(user, now) != "pending":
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
    # Deleted twice at once: the first email's link is dead already, so it needn't go.
    await outbox.skip_waiting(db, user.id, outbox.RESTORE)
    await _queue_link(db, user, deadline, now, templates.account_restore)
    return True


async def email_link_again(
    db: AsyncSession, user: User, now: datetime, reset_kind: str, per_hour: int
) -> bool:
    """Forgot password, for an account waiting to be deleted: the first email once more,
    with a link of its own. False when none goes. The caller holds `lock_user`.

    Restore emails and password resets (*reset_kind*) count together towards *per_hour*.
    Never to an unconfirmed address, as in `email_restore_link`.
    """
    deadline = user.hard_delete_after
    if deadline is None or user.is_admin or user.email_verified_at is None:
        return False
    hour_ago = now - timedelta(hours=1)
    sent = await outbox.queued_since(db, user.id, outbox.RESTORE, hour_ago)
    sent += await outbox.queued_since(db, user.id, reset_kind, hour_ago)
    if sent >= per_hour:
        return False
    # Anyone can type this address, and the earlier emails say their links work until the
    # deadline: those keep working.
    await _queue_link(db, user, deadline, now, templates.account_restore, keep_older=True)
    return True


async def last_chance_ids(db: AsyncSession, now: datetime) -> list[uuid.UUID]:
    """Accounts in their last day. `queue_last_chance` checks each again, under its lock."""
    ids = await db.scalars(
        select(User.id)
        .where(
            User.deleted_at.is_not(None),
            User.hard_delete_after > now,
            User.hard_delete_after <= now + LAST_CHANCE,
            User.email_verified_at.is_not(None),
            User.is_admin.is_(False),
        )
        .order_by(User.hard_delete_after, User.id)
    )
    return list(ids)


async def queue_last_chance(db: AsyncSession, user_id: uuid.UUID, now: datetime) -> bool:
    """Queue one person's last-chance email, once per deletion. False when none goes.

    The outbox itself says whether it was done, whatever became of it, so a repeated or
    late run sends no second one: one with this subject, this close to the deadline. The
    subject tells it from a link asked for with Forgot password, which doesn't replace it.
    """
    user = await lock_user(db, user_id)
    if user is None or user.is_admin or user.email_verified_at is None:
        return False
    deadline = user.hard_delete_after
    if deadline is None or deletion_state(user, now) != "pending" or deadline > now + LAST_CHANCE:
        return False
    if await outbox.queued_since(
        db,
        user.id,
        outbox.RESTORE,
        deadline - 2 * LAST_CHANCE,
        subject=templates.LAST_CHANCE_SUBJECT,
    ):
        return False
    # The first email says its link works until the deadline, and it may be the one they
    # open: both work, and restoring ends both.
    await _queue_link(db, user, deadline, now, templates.account_last_chance, keep_older=True)
    return True


async def _queue_link(
    db: AsyncSession,
    user: User,
    deadline: datetime,
    now: datetime,
    template: Callable[[str, str], templates.Rendered],
    *,
    keep_older: bool = False,
) -> None:
    raw = await issue_token(db, user, "restore", now, expires_at=deadline, keep_older=keep_older)
    link = f"{get_settings().web_base_url.rstrip('/')}/restore/{raw}"
    when = templates.moment(deadline.astimezone(await zone_for(db, user)))
    await outbox.enqueue(
        db,
        user_id=user.id,
        to=user.email,
        kind=outbox.RESTORE,
        rendered=template(link, when),
    )
