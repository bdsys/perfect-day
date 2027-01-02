"""The email outbox (row 127): request handlers add rows, the `dispatch_email` beat task
sends them. `enqueue` never commits, so a rolled-back request sends nothing.

Status: pending, then sent or failed; a round-up whose person turned it off or asked to
delete their account before it went, or a restore link whose account was restored or is
past its deadline, or a notice of entries that no longer share
themselves, is `skipped` (never sent, not counted as sent).

`last_error` keeps a SendError code only, never body text. Each send is counted in
`email_daily_sends`, which outlives the rows, so the daily cap still counts mail to an
account deleted since.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import deletion_state
from app.core.config import get_settings
from app.models import EmailDailySends, EmailOutbox, User
from app.services.email.sender import (
    Limit,
    OutgoingEmail,
    Sender,
    SendError,
    undeliverable,
)
from app.services.email.templates import Rendered

BACKOFF = [1, 5, 30, 120]  # minutes after the 1st..4th failed attempt
log = structlog.get_logger()

ROUNDUP = "weekly_roundup"
RESTORE = "account_restore"
DATA_DOWNLOADED = "data_downloaded"
SELF_SHARE = "self_share"
# Their bodies hold a single-use link that acts on an account: cleared once sent (R8, R13).
LINK_KINDS = frozenset({"confirm_email", "password_reset", RESTORE})
BODY_KEEP = timedelta(days=7)
ROW_KEEP = timedelta(days=30)
# A round-up whose 4 retries are used up on an error that may pass keeps trying every 2
# hours for a day after it was queued, so a few hours' outage does not cost the week.
ROUNDUP_RETRY = timedelta(hours=2)
ROUNDUP_PATIENCE = timedelta(days=1)
# Resend's per-second limit: wait what its retry-after says, within these bounds.
RATE_WAIT_MIN = timedelta(seconds=1)
RATE_WAIT_MAX = timedelta(seconds=60)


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


async def queued_since(
    db: AsyncSession, user_id: uuid.UUID, kind: str, since: datetime, *, subject: str | None = None
) -> int:
    """Emails of *kind* (and *subject*, if given) queued for this person after *since*,
    whatever became of them."""
    query = (
        select(func.count())
        .select_from(EmailOutbox)
        .where(
            EmailOutbox.user_id == user_id,
            EmailOutbox.kind == kind,
            EmailOutbox.created_at > since,
        )
    )
    if subject is not None:
        query = query.where(EmailOutbox.subject == subject)
    return int(await db.scalar(query) or 0)


async def skip_waiting(db: AsyncSession, user_id: uuid.UUID, kind: str) -> None:
    """Never send this person's waiting emails of *kind*. One being sent right now is left
    alone, so the request doesn't wait on Resend. Never commits."""
    waiting = (
        select(EmailOutbox.id)
        .where(
            EmailOutbox.user_id == user_id,
            EmailOutbox.kind == kind,
            EmailOutbox.status == "pending",
        )
        .with_for_update(skip_locked=True)
    )
    await db.execute(
        update(EmailOutbox)
        .where(EmailOutbox.id.in_(waiting))
        .values(status="skipped", text_body=None, html_body=None)
        .execution_options(synchronize_session=False)
    )


def _utc_day_start(now: datetime) -> datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


async def sent_today(db: AsyncSession, now: datetime) -> int:
    """Emails sent so far in this UTC day (Resend's free-plan day, 00:00 to 24:00 UTC)."""
    sent = await db.scalar(
        select(EmailDailySends.sent).where(EmailDailySends.day == now.astimezone(UTC).date())
    )
    return int(sent or 0)


async def _count_sent(db: AsyncSession, now: datetime) -> None:
    day = now.astimezone(UTC).date()
    await db.execute(
        insert(EmailDailySends)
        .values(day=day, sent=1)
        .on_conflict_do_update(
            index_elements=[EmailDailySends.day], set_={"sent": EmailDailySends.sent + 1}
        )
    )


async def hold_pending(db: AsyncSession, until: datetime) -> None:
    """Move every pending email due before *until* to *until*: Resend's daily or monthly
    quota is spent, so asking again sooner only gets another 429."""
    await db.execute(
        update(EmailOutbox)
        .where(EmailOutbox.status == "pending", EmailOutbox.next_attempt_at < until)
        .values(next_attempt_at=until)
    )
    await db.commit()


def limit_lifts_at(limit: Limit, now: datetime, retry_after: float | None = None) -> datetime:
    """When to ask Resend again after a 429. The daily quota resets at midnight UTC; the
    monthly one is tried again daily, since its reset date depends on the account."""
    if limit == "rate":
        wait = timedelta(seconds=retry_after or 0)
        return now + min(max(wait, RATE_WAIT_MIN), RATE_WAIT_MAX)
    return _utc_day_start(now) + timedelta(days=1)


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


async def _still_wanted(db: AsyncSession, row: EmailOutbox, now: datetime) -> bool:
    if row.kind == ROUNDUP:
        return await _roundup_still_wanted(db, row.user_id, now)
    if row.kind == SELF_SHARE:
        from app.services.email.share_notice import wants_it
        from app.services.self_share import running

        user = await db.get(User, row.user_id, populate_existing=True)
        # Late, they may all be stopped, or shared.
        return user is not None and wants_it(user, now) and bool(await running(db, user.id))
    if row.kind == RESTORE:
        user = await db.get(User, row.user_id, populate_existing=True)
        return user is not None and deletion_state(user, now) == "pending"
    return True


async def send_one(
    db: AsyncSession, outbox_id: uuid.UUID, sender: Sender, now: datetime
) -> Limit | None:
    """Send one row if it is still pending and due. Locks it so two workers never
    send the same mail; commits the outcome. Returns the Resend limit a 429 hit, if any,
    so the caller stops calling Resend for now."""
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
        return None

    # Mail can wait hours or days (the cap, a Resend limit, no key yet). A round-up the
    # person turned off or whose account is being deleted meanwhile never goes, nor does a
    # restore link with nothing left to restore.
    if not await _still_wanted(db, row, now):
        row.status = "skipped"
        row.text_body = None
        row.html_body = None
        await db.commit()
        return None

    # Never hand Resend an address that cannot receive mail (the smoke test's sign-ups).
    # The log sender keeps them: dev and the browser tests read links from @example.com.
    if getattr(sender, "delivers", False) and undeliverable(row.to_address):
        row.status = "skipped"
        row.last_error = "reserved_domain"
        row.text_body = None
        row.html_body = None
        await db.commit()
        return None

    # The cap holds here too, so a direct send_email call cannot skip it.
    if row.kind == ROUNDUP and await sent_today(db, now) >= get_settings().email_daily_cap:
        row.next_attempt_at = _utc_day_start(now) + timedelta(days=1)
        await db.commit()
        return None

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
        if exc.limit is not None:
            # Resend's limit, not the mail's fault: the attempt does not count.
            row.next_attempt_at = limit_lifts_at(exc.limit, now, exc.retry_after)
            await db.commit()
            return exc.limit
        _failed_attempt(row, exc.retryable, now)
        _log_failure(row)
    except Exception as exc:  # noqa: BLE001 - an error the sender did not expect: back off
        row.last_error = _crash_code(exc)
        _failed_attempt(row, True, now)
        _log_failure(row)
    else:
        row.status = "sent"
        row.provider_id = provider_id
        row.sent_at = now
        row.last_error = None
        _drop_link(row)
        await _count_sent(db, now)
    await db.commit()
    return None


def _log_failure(row: EmailOutbox) -> None:
    """One line per failed try, for the Logs page (the admin card links the latest
    failure there): the code and the try, never the address or the text."""
    log.warning(
        "email_send_failed",
        outbox_id=str(row.id),
        kind=row.kind,
        code=row.last_error,
        attempts=row.attempts,
        gave_up=row.status == "failed",
    )


def _crash_code(exc: BaseException) -> str:
    """What `last_error` keeps for an unexpected error: its type, never its message."""
    return f"error:{type(exc).__name__}"[:80]


def _failed_attempt(row: EmailOutbox, retryable: bool, now: datetime) -> None:
    """Count a failed try: wait per BACKOFF, a round-up every 2 hours for a day after
    that, then give up."""
    row.attempts += 1
    delay = next_delay(row.attempts) if retryable else None
    if (
        delay is None
        and retryable
        and row.kind == ROUNDUP
        and now + ROUNDUP_RETRY <= row.created_at + ROUNDUP_PATIENCE
    ):
        delay = ROUNDUP_RETRY
    if delay is None:
        row.status = "failed"
        row.next_attempt_at = now  # a failed row is never tried again: this is when it gave up
        _drop_link(row)
    else:
        row.next_attempt_at = now + delay


async def note_crash(
    db: AsyncSession, outbox_id: uuid.UUID, exc: BaseException, now: datetime
) -> None:
    """send_one crashed outside the sender (a database error, a bug): count a failed try
    so the mail backs off instead of being picked again every minute. In its own
    transaction; a row another worker holds, or no longer pending, is left alone."""
    await db.rollback()
    row = (
        await db.execute(
            select(EmailOutbox)
            .where(EmailOutbox.id == outbox_id, EmailOutbox.status == "pending")
            .with_for_update(skip_locked=True)
        )
    ).scalar_one_or_none()
    if row is None:
        await db.rollback()
        return
    row.last_error = _crash_code(exc)
    _failed_attempt(row, True, now)
    _log_failure(row)
    await db.commit()


def _drop_link(row: EmailOutbox) -> None:
    """Clear a link email's bodies once it is done with, sent or failed (R8, R13). With
    the log sender (dev, CI, e2e) the dev mailbox reads links from the bodies."""
    if row.kind in LINK_KINDS and get_settings().resend_api_key:
        row.text_body = None
        row.html_body = None


async def prune(db: AsyncSession, now: datetime) -> None:
    """Drop bodies of mail sent, or failed, over 7 days ago; drop rows, and day counts,
    over 30 days old."""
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
    await db.execute(
        delete(EmailDailySends).where(EmailDailySends.day < (now.astimezone(UTC) - ROW_KEEP).date())
    )
    await db.commit()
