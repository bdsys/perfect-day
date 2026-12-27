"""Is the local model good enough yet? Run it on real entries and compare (row 28).

For the most recently drafted entries, builds the plain events-only prompt (never the
parent's own text: the stored draft may have been edited), asks the gateway once, and
applies the same JSON and fact checks a real draft gets. Writes nothing, reserves no
draft and never calls Anthropic or Gemini. Used by ``admin.sh llm compare``.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.core.agreement import ai_allowed
from app.core.auth import deletion_state
from app.models import Diary, Entry, Event, LLMGeneration, User
from app.services.entry_access import JUST_US
from app.services.llm_gateway import DRAFT_SECONDS
from app.services.temperature import TemperatureUnit
from app.workers.llm import (
    SYSTEM_PROMPT_EVENTS,
    _parse_json_reply,
    _strip_markdown,
    build_prompt,
    validate_citation,
)
from app.workers.llm_providers import GatewayFailure, GatewayProvider, LLMProvider


@dataclass
class CompareRow:
    entry_id: uuid.UUID
    entry_date: date
    passed: bool
    reason: str | None
    seconds: float
    local_title: str | None
    local_body: str | None
    stored_title: str | None
    stored_body: str | None


async def _entries(db: AsyncSession, limit: int) -> list[Entry]:
    latest = func.max(LLMGeneration.created_at)
    newest = (
        select(LLMGeneration.entry_id, latest.label("drafted_at"))
        .where(LLMGeneration.status == "success")
        .group_by(LLMGeneration.entry_id)
        .subquery()
    )
    has_event = select(Event.id).where(Event.entry_id == Entry.id).exists()
    rows = await db.execute(
        select(Entry)
        .join(newest, newest.c.entry_id == Entry.id)
        .where(Entry.deleted_at.is_(None), Entry.status != JUST_US, has_event)
        .order_by(newest.c.drafted_at.desc())
        .limit(limit)
        .options(selectinload(Entry.events), selectinload(Entry.enrichments))
    )
    return list(rows.scalars())


async def _one(entry: Entry, diary: Diary, owner: User | None, provider: LLMProvider) -> CompareRow:
    unit: TemperatureUnit = "C" if owner is not None and owner.temperature_unit == "C" else "F"
    events = sorted(entry.events, key=lambda e: e.occurred_at or datetime.min.replace(tzinfo=UTC))
    context, data = build_prompt(
        diary, entry, events, entry.enrichments, mode="events", body_seed="", temperature_unit=unit
    )
    row = CompareRow(
        entry_id=entry.id,
        entry_date=entry.entry_date,
        passed=False,
        reason=None,
        seconds=0.0,
        local_title=None,
        local_body=None,
        stored_title=entry.title,
        stored_body=entry.body_markdown,
    )
    started = time.monotonic()
    try:
        async with asyncio.timeout(DRAFT_SECONDS):
            result = await provider.generate(SYSTEM_PROMPT_EVENTS, context, data)
    except TimeoutError:
        row.reason = "timeout"
    except GatewayFailure as e:
        row.reason = e.reason
    except Exception as e:  # never the message: it could carry event text
        row.reason = f"error: {type(e).__name__}"
    row.seconds = round(time.monotonic() - started, 1)
    if row.reason:
        return row
    parsed = _parse_json_reply(result.raw_text)
    if parsed is None:
        row.reason = "not_json"
        return row
    for key in ("title", "body_markdown"):
        if isinstance(parsed.get(key), str):
            parsed[key] = _strip_markdown(parsed[key])
    row.local_title = parsed.get("title")
    row.local_body = parsed.get("body_markdown")
    valid, err, _ = validate_citation(
        parsed,
        events,
        mode="events",
        body_seed="",
        enrichments=entry.enrichments,
        known_words=diary.subject_name or "",
        temperature_unit=unit,
    )
    row.passed = bool(valid)
    row.reason = None if valid else f"fact_check: {err}"
    return row


async def compare_entries(
    limit: int = 10,
    *,
    provider: LLMProvider | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> list[CompareRow]:
    if session_factory is None:
        from app.core.database import get_session_factory

        session_factory = get_session_factory()
    provider = provider or GatewayProvider()
    async with session_factory() as db:
        entries = await _entries(db, limit)
        rows = []
        for entry in entries:
            diary = await db.get(Diary, entry.diary_id)
            if diary is None:
                continue
            owner = await db.get(User, diary.owner_user_id)
            if owner is None or deletion_state(owner) != "active":
                continue  # as for real drafts: a deleted account's events go nowhere
            if not ai_allowed(owner):
                continue  # rows 112, 133: nor do the events of an owner who has not agreed
            rows.append(await _one(entry, diary, owner, provider))
        await db.rollback()  # nothing here is ever written
    return rows
