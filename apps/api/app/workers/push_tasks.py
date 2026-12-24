"""Celery task for phone notices about new entries (app/services/entry_notices.py)."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime

import structlog

from app.workers.celery_app import celery_app
from app.workers.utils import run_sync

log = structlog.get_logger()


@celery_app.task(name="app.workers.push_tasks.send_entry_notices")
def send_entry_notices() -> None:
    run_sync(_send_entry_notices())


async def _send_entry_notices(now: datetime | None = None) -> None:
    import httpx

    from app.services import web_push
    from app.services.entry_notices import forget_ended, people_with_news, tell
    from app.workers.utils import db_session

    now = now or datetime.now(UTC)
    async with db_session() as db:
        forgotten = await forget_ended(db)
        ids = await people_with_news(db, now) if web_push.public_key() else []
    if forgotten:
        log.info("push_subscriptions_forgotten", count=forgotten)
    if not ids:
        return
    counts: Counter[str] = Counter()
    # No proxy or other setting from the environment: these requests go to three known places.
    async with httpx.AsyncClient(timeout=web_push.TIMEOUT, trust_env=False) as client:
        for user_id in ids:
            # One session per person: one bad account leaves the others alone.
            try:
                async with db_session() as db:
                    counts += await tell(db, client, user_id, now)
            except Exception as exc:  # noqa: BLE001
                log.warning("entry_notice_failed", user_id=str(user_id), error=type(exc).__name__)
    if counts:
        log.info("entry_notices", **counts)
