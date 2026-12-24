"""Celery tasks for the email outbox (row 127)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import structlog

from app.workers.celery_app import celery_app
from app.workers.utils import run_sync

if TYPE_CHECKING:
    from app.services.email.sender import Limit, Sender

log = structlog.get_logger()


@celery_app.task(name="app.workers.email_tasks.send_email")
def send_email(outbox_id: str) -> None:
    """Send one row now. Callers use it after their own commit; `dispatch_email`
    is the safety net."""
    run_sync(_send_email(uuid.UUID(outbox_id)))


async def _send_email(outbox_id: uuid.UUID) -> None:
    from app.services.email.sender import get_sender

    sender = get_sender()
    if sender is None:
        log.warning("email_not_sent", reason="no_resend_key", waiting=1)
        return
    await _send_or_note_crash(outbox_id, sender)


async def _send_or_note_crash(outbox_id: uuid.UUID, sender: Sender) -> Limit | None:
    """send_one in its own session. A crash outside the sender counts as a failed try
    (note_crash), so a mail that keeps crashing backs off instead of being picked again
    every minute. Returns the Resend limit hit, if any."""
    from app.services.email.outbox import note_crash, send_one
    from app.workers.utils import db_session

    try:
        async with db_session() as db:
            return await send_one(db, outbox_id, sender, datetime.now(UTC))
    except Exception as exc:  # noqa: BLE001
        log.warning("email_dispatch_failed", outbox_id=str(outbox_id), error=type(exc).__name__)
        try:
            async with db_session() as db:
                await note_crash(db, outbox_id, exc, datetime.now(UTC))
        except Exception as again:  # noqa: BLE001 - the database itself may be down
            log.warning(
                "email_crash_not_noted", outbox_id=str(outbox_id), error=type(again).__name__
            )
        return None


@celery_app.task(name="app.workers.email_tasks.dispatch_email")
def dispatch_email() -> None:
    run_sync(_dispatch_email())


async def _dispatch_email() -> None:
    from app.services.email.outbox import due_ids, hold_pending, limit_lifts_at
    from app.services.email.sender import get_sender
    from app.workers.utils import db_session

    sender = get_sender()
    async with db_session() as db:
        ids = await due_ids(db, datetime.now(UTC))
    if sender is None:
        # Production without RESEND_API_KEY (R18): the rows wait as pending, untouched,
        # and go once a key is set and the worker restarted. Said only while mail waits.
        if ids:
            log.warning("email_not_sent", reason="no_resend_key", waiting=len(ids))
        return
    tried = 0
    for outbox_id in ids:
        # One session per row: a failure on one mail leaves the others alone.
        tried += 1
        limit = await _send_or_note_crash(outbox_id, sender)
        if limit is None:
            continue
        # Resend refused for a limit: every other call now would be refused too.
        log.warning("email_limit_hit", limit=limit, waiting=len(ids) - tried)
        if limit != "rate":
            async with db_session() as db:
                await hold_pending(db, limit_lifts_at(limit, datetime.now(UTC)))
        break
    if ids:
        log.info("dispatch_email", count=tried)


@celery_app.task(name="app.workers.email_tasks.prune_email_outbox")
def prune_email_outbox() -> None:
    run_sync(_prune())


async def _prune() -> None:
    from app.services.email.outbox import prune
    from app.workers.utils import db_session

    async with db_session() as db:
        await prune(db, datetime.now(UTC))


@celery_app.task(name="app.workers.email_tasks.send_roundups")
def send_roundups() -> None:
    run_sync(_send_roundups())


async def _send_roundups(now: datetime | None = None) -> None:
    """Queue the weekly round-up for everyone whose Saturday 09:00 hour it is. Only
    enqueues (and marks it sent); `dispatch_email` sends within a minute."""
    from app.services.email.roundup import due_user_ids, queue_roundup
    from app.workers.utils import db_session

    now = now or datetime.now(UTC)
    async with db_session() as db:
        ids = await due_user_ids(db, now)
    queued = 0
    for user_id in ids:
        # One transaction per person: one bad account leaves the others alone.
        try:
            async with db_session() as db:
                queued += await queue_roundup(db, user_id, now)
        except Exception as exc:  # noqa: BLE001
            log.warning("roundup_failed", user_id=str(user_id), error=type(exc).__name__)
    if ids:
        log.info("send_roundups", due=len(ids), queued=queued)


@celery_app.task(name="app.workers.email_tasks.send_last_chances")
def send_last_chances() -> None:
    run_sync(_send_last_chances())


async def _send_last_chances() -> None:
    """Queue the last-chance email for every deleted account in its last day (row 49).
    Only enqueues; `dispatch_email` sends within a minute."""
    from app.services.account_restore import last_chance_ids, queue_last_chance
    from app.workers.utils import db_session

    async with db_session() as db:
        ids = await last_chance_ids(db, datetime.now(UTC))
    queued = 0
    for user_id in ids:
        # One transaction per person: one bad account leaves the others alone.
        try:
            async with db_session() as db:
                queued += await queue_last_chance(db, user_id, datetime.now(UTC))
        except Exception as exc:  # noqa: BLE001
            log.warning("last_chance_failed", user_id=str(user_id), error=type(exc).__name__)
    if ids:
        log.info("send_last_chances", due=len(ids), queued=queued)
