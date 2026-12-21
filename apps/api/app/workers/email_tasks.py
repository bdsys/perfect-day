"""Celery tasks for the email outbox (row 127)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import structlog

from app.workers.celery_app import celery_app
from app.workers.utils import run_sync

log = structlog.get_logger()


@celery_app.task(name="app.workers.email_tasks.send_email")
def send_email(outbox_id: str) -> None:
    """Send one row now. Callers use it after their own commit; `dispatch_email`
    is the safety net."""
    run_sync(_send_email(uuid.UUID(outbox_id)))


async def _send_email(outbox_id: uuid.UUID) -> None:
    from app.services.email.outbox import send_one
    from app.services.email.sender import get_sender
    from app.workers.utils import db_session

    sender = get_sender()
    if sender is None:
        log.warning("email_not_sent", reason="no_resend_key", waiting=1)
        return
    async with db_session() as db:
        await send_one(db, outbox_id, sender, datetime.now(UTC))


@celery_app.task(name="app.workers.email_tasks.dispatch_email")
def dispatch_email() -> None:
    run_sync(_dispatch_email())


async def _dispatch_email() -> None:
    from app.services.email.outbox import due_ids, send_one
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
    for outbox_id in ids:
        # One session per row: a failure on one mail leaves the others alone.
        try:
            async with db_session() as db:
                await send_one(db, outbox_id, sender, datetime.now(UTC))
        except Exception as exc:  # noqa: BLE001
            log.warning("email_dispatch_failed", outbox_id=str(outbox_id), error=type(exc).__name__)
    if ids:
        log.info("dispatch_email", count=len(ids))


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
    """Queue the weekly round-up for everyone whose Sunday 09:00 hour it is. Only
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
