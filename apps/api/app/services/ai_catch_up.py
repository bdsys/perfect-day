"""Drafts skipped while an owner had not agreed to the AI (tracker row 112).

The drafting worker skips a diary whose owner has not agreed: the entry is kept, with no
text, and nothing retries it. When the owner agrees, those entries get their drafts. If the
queue is down at that moment, `retry_missed` (a beat job) makes up for it.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.agreement import ai_allowed
from app.models import AiDraftJob, Diary, Entry, Event, LLMGeneration, User
from app.services.read_only import read_only_diary_ids

log = structlog.get_logger()

# Newest first. The owner's monthly drafts still apply: past the limit the worker writes
# the plain list of events instead, as for any draft.
MAX_CATCH_UP = 50

# The agreement's own request queues the drafts first; the retry stays out of its way.
RETRY_AFTER = timedelta(minutes=10)
RETRY_FOR = timedelta(days=7)
# An entry whose draft breaks every time must not call the AI every ten minutes for a week.
MAX_TRIES = 3


async def skipped_draft_entries(
    db: AsyncSession,
    owner_id: uuid.UUID,
    *,
    made_before: datetime | None = None,
    not_in: Collection[uuid.UUID] = (),
    limit: int | None = None,
) -> list[uuid.UUID]:
    """The owner's live draft entries with events, no text and no draft ever tried.

    *made_before* and *not_in* (diaries) narrow it for the retry, which also leaves out
    what is queued already.
    """
    query = select(Entry.id).join(Diary, Diary.id == Entry.diary_id)
    query = query.where(
        Diary.owner_user_id == owner_id,
        Diary.deleted_at.is_(None),
        Entry.deleted_at.is_(None),
        Entry.status == "draft",
        or_(Entry.body_markdown.is_(None), Entry.body_markdown == ""),
        exists().where(Event.entry_id == Entry.id),
        ~exists().where(LLMGeneration.entry_id == Entry.id),
    )
    if made_before is not None:
        query = query.where(
            Entry.created_at < made_before, ~exists().where(AiDraftJob.entry_id == Entry.id)
        )
    if not_in:
        query = query.where(Diary.id.not_in(not_in))
    rows = await db.execute(
        query.order_by(Entry.entry_date.desc(), Entry.id).limit(
            MAX_CATCH_UP if limit is None else limit
        )
    )
    return list(rows.scalars())


async def draft_skipped_entries(db: AsyncSession, owner_id: uuid.UUID) -> int:
    """Queue the skipped drafts; returns how many were queued."""
    from app.workers.tasks import enqueue_entry_draft

    entry_ids = await skipped_draft_entries(db, owner_id)
    for entry_id in entry_ids:
        await enqueue_entry_draft(entry_id)
    return len(entry_ids)


async def _caught_up(db: AsyncSession, owner_id: uuid.UUID, agreed_at: datetime) -> int:
    """Entries from before the agreement whose first draft was queued or tried since."""
    tried = exists().where(LLMGeneration.entry_id == Entry.id)
    count = await db.scalar(
        select(func.count())
        .select_from(Entry)
        .join(Diary, Diary.id == Entry.diary_id)
        .where(
            Diary.owner_user_id == owner_id,
            Entry.created_at < agreed_at,
            or_(tried, exists().where(AiDraftJob.entry_id == Entry.id)),
            ~tried.where(LLMGeneration.created_at < agreed_at),
        )
    )
    return int(count or 0)


async def retry_missed(db: AsyncSession, now: datetime | None = None) -> int:
    """Queue drafts still missing for people who agreed in the last RETRY_FOR.

    Only entries from before the agreement, at most MAX_CATCH_UP for each person with what
    was caught up already, and MAX_TRIES each. Nobody who hasn't agreed is looked at, and
    the drafting worker checks the agreement again before anything goes to the AI.
    """
    from app.core.dependencies import get_redis
    from app.workers.tasks import enqueue_entry_draft

    now = now or datetime.now(UTC)
    owners = (
        await db.execute(
            select(User).where(
                User.ai_agreed_at <= now - RETRY_AFTER,
                User.ai_agreed_at > now - RETRY_FOR,
                User.deleted_at.is_(None),
                User.hard_delete_after.is_(None),
            )
        )
    ).scalars()
    waiting = [
        (u.id, u.subscription_tier, u.ai_agreed_at)
        for u in owners
        if u.ai_agreed_at is not None and ai_allowed(u)
    ]
    redis = get_redis()
    queued = 0
    for owner_id, tier, agreed_at in waiting:
        room = MAX_CATCH_UP - await _caught_up(db, owner_id, agreed_at)
        if room <= 0:
            continue
        entry_ids = await skipped_draft_entries(
            db,
            owner_id,
            made_before=agreed_at,
            # The worker skips these without a trace, so they would come back every time.
            not_in=await read_only_diary_ids(db, owner_id, tier),
            limit=room,
        )
        for entry_id in entry_ids:
            key = f"ai_catch_up_tries:{entry_id}"
            if int(await redis.get(key) or 0) >= MAX_TRIES:
                continue
            await enqueue_entry_draft(entry_id)
            await redis.incr(key)
            await redis.expire(key, RETRY_FOR + timedelta(days=1))
            queued += 1
    if queued:
        log.info("ai_catch_up_retried", queued=queued)
    return queued
