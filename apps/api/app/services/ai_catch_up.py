"""Drafts skipped while an owner had not agreed to the AI (tracker row 112).

The drafting worker skips a diary whose owner has not agreed: the entry is kept, with no
text, and nothing retries it. When the owner agrees, those entries get their drafts.
"""

from __future__ import annotations

import uuid

from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Diary, Entry, Event, LLMGeneration

# Newest first. The owner's monthly drafts still apply: past the limit the worker writes
# the plain list of events instead, as for any draft.
MAX_CATCH_UP = 50


async def skipped_draft_entries(db: AsyncSession, owner_id: uuid.UUID) -> list[uuid.UUID]:
    """The owner's live draft entries with events, no text and no draft ever tried."""
    rows = await db.execute(
        select(Entry.id)
        .join(Diary, Diary.id == Entry.diary_id)
        .where(
            Diary.owner_user_id == owner_id,
            Diary.deleted_at.is_(None),
            Entry.deleted_at.is_(None),
            Entry.status == "draft",
            or_(Entry.body_markdown.is_(None), Entry.body_markdown == ""),
            exists().where(Event.entry_id == Entry.id),
            ~exists().where(LLMGeneration.entry_id == Entry.id),
        )
        .order_by(Entry.entry_date.desc(), Entry.id)
        .limit(MAX_CATCH_UP)
    )
    return list(rows.scalars())


async def draft_skipped_entries(db: AsyncSession, owner_id: uuid.UUID) -> int:
    """Queue the skipped drafts; returns how many were queued."""
    from app.workers.tasks import enqueue_entry_draft

    entry_ids = await skipped_draft_entries(db, owner_id)
    for entry_id in entry_ids:
        await enqueue_entry_draft(entry_id)
    return len(entry_ids)
