"""The email outbox (row 127): request handlers add rows, the `dispatch_email` beat task
sends them. `enqueue` never commits, so a rolled-back request sends nothing.

Status: pending, then sent or failed; a round-up whose person turned it off or asked to
delete their account before it went is `skipped` (never sent, not counted as sent).

`last_error` keeps a SendError code only, never body text.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import deletion_state
from app.core.config import get_settings
from app.models import EmailOutbox, User
from app.services.email.sender import OutgoingEmail, Sender, SendError, undeliverable
from app.services.email.templates import Rendered

BACKOFF = [1, 5, 30, 120]  # minutes after the 1st..4th failed attempt
ROUNDUP = "weekly_roundup"
# Their bodies hold a single-use link that signs someone in: cleared once sent (R8, R13).
LINK_KINDS = frozenset({"confirm_email", "password_reset"})
BODY_KEEP = timedelta(days=7)
ROW_KEEP = timedelta(days=30)


def next_delay(attempts: int) -> timedelta | None:
    """Wait after `attempts` failed tries; None once the 4th retry is used up."""
    if 1 <= attempts <= len(BACKOFF):
        return timedelta(minutes=BACKOFF[attempts - 1])
    return None


async def enqueue(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    to: str,
    kind: str,
    rendered: Rendered,
    headers: dict[str, str] | None = None,
) -> EmailOutbox:
    row = EmailOutbox(
        id=uuid.uuid4(),
        user_id=user_id,
        to_address=to,
        kind=kind,
        subject=rendered.subject,
        text_body=rendered.text,
        html_body=rendered.html,
        headers=headers or {},
    )
    db.add(row)
    return row


def _utc_day_start(now: datetime) -> datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


async def sent_today(db: AsyncSession, now: datetime) -> int:
    start = _utc_day_start(now)
    res = await db.execute(
        select(func.count())
        .select_from(EmailOutbox)
        .where(
            EmailOutbox.status == "sent",
            EmailOutbox.sent_at >= start,
            EmailOutbox.sent_at < start + timedelta(days=1),
        )
    )
    return int(res.scalar_one())


async def due_ids(db: AsyncSession, now: datetime, limit: int = 50) -> list[uuid.UUID]:
    """Pending rows that are due: account emails first, then round-ups (only while
    today's cap has room), oldest first within each."""
    remaining = get_settings().email_daily_cap - await sent_today(db, now)
    base = select(EmailOutbox.id).where(
        EmailOutbox.status == "pending", EmailOutbox.next_attempt_at <= now
    )
    order = (EmailOutbox.next_attempt_at, EmailOutbox.created_at)
    account = (
        await db.execute(base.where(EmailOutbox.kind != ROUNDUP).order_by(*order).limit(limit))
    ).scalars().all()
    ids = list(account)
    room = min(limit - len(ids), remaining)
    if room > 0:
        roundups = (
            await db.execute(base.where(EmailOutbox.kind == ROUNDUP).order_by(*order).limit(room))
        ).scalars().all()
        ids.extend(roundups)
    return ids


async def _roundup_still_wanted(db: AsyncSession, user_id: uuid.UUID, now: datetime) -> bool:
    user = await db.get(User, user_id, populate_existing=True)
    return (
        user is not None and user.notify_roundup and deletion_state(user, now) == "active"
    )


async def send_one(db: AsyncSession, outbox_id: uuid.UUID, sender: Sender, now: datetime) -> None:
    """Send one row if it is still pending and due. Locks it so two workers never
    send the same mail; commits the outcome."""
    row = (
        await db.execute(
            select(EmailOutbox)
            .where(
                EmailOutbox.id == outbox_id,
                EmailOutbox.status == "pending",
                EmailOutbox.next_attempt_at <= now,
            )
            .with_for_update(skip_locked=True)
        )
    ).scalar_one_or_none()
    if row is None:
        await db.rollback()
        return

    # A round-up can wait hours or days (the cap, no key yet): if the person turned it
    # off or asked to delete their account meanwhile, it never goes.
    if row.kind == ROUNDUP and not await _roundup_still_wanted(db, row.user_id, now):
        row.status = "skipped"
        row.text_body = None
        row.html_body = None
        await db.commit()
        return

    # Never hand Resend an address that cannot receive mail (the smoke test's sign-ups).
    # The log sender keeps them: dev and the browser tests read links from @example.com.
    if getattr(sender, "delivers", False) and undeliverable(row.to_address):
        row.status = "skipped"
        row.last_error = "reserved_domain"
        row.text_body = None
        row.html_body = None
        await db.commit()
        return

    # The cap holds here too, so a direct send_email call cannot skip it.
    if row.kind == ROUNDUP and await sent_today(db, now) >= get_settings().email_daily_cap:
        row.next_attempt_at = _utc_day_start(now) + timedelta(days=1)
        await db.commit()
        return

    msg = OutgoingEmail(
        to=row.to_address,
        subject=row.subject,
        text=row.text_body or "",
        html=row.html_body or "",
        headers=dict(row.headers or {}),
        idempotency_key=str(row.id),
    )
    try:
        provider_id = await sender.send(msg)
    except SendError as exc:
        row.last_error = exc.code
        if exc.retry_next_hour:
            # Rate limited: not the mail's fault, so the attempt does not count.
            row.next_attempt_at = now.replace(minute=0, second=0, microsecond=0) + timedelta(
                hours=1
            )
        else:
            row.attempts += 1
            delay = next_delay(row.attempts) if exc.retryable else None
            if delay is None:
                row.status = "failed"
                _drop_link(row)
            else:
                row.next_attempt_at = now + delay
    else:
        row.status = "sent"
        row.provider_id = provider_id
        row.sent_at = now
        row.last_error = None
        _drop_link(row)
    await db.commit()


def _drop_link(row: EmailOutbox) -> None:
    """Clear a link email's bodies once it is done with, sent or failed (R8, R13). With
    the log sender (dev, CI, e2e) the dev mailbox reads links from the bodies."""
    if row.kind in LINK_KINDS and get_settings().resend_api_key:
        row.text_body = None
        row.html_body = None


async def prune(db: AsyncSession, now: datetime) -> None:
    """Drop bodies of mail sent, or failed, over 7 days ago; drop rows over 30 days old."""
    await db.execute(
        update(EmailOutbox)
        .where(
            or_(
                and_(EmailOutbox.status == "sent", EmailOutbox.sent_at < now - BODY_KEEP),
                and_(EmailOutbox.status == "failed", EmailOutbox.created_at < now - BODY_KEEP),
            )
        )
        .values(text_body=None, html_body=None)
    )
    await db.execute(delete(EmailOutbox).where(EmailOutbox.created_at < now - ROW_KEEP))
    await db.commit()
