"""The question after a manual pick: "Always add ...?"

Asked on the entry the pick opened. One tap makes a rule for that event's title.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AutoCreationRule, Diary, Entry
from app.services.read_only import is_diary_read_only
from app.workers.rules import match_event, tidy


def always_condition(title: str) -> dict:
    return {"field": "title", "op": "equals", "value": title}


async def always_title(db: AsyncSession, entry: Entry, diary: Diary) -> str | None:
    """The title to ask about, or None when there is nothing to ask.

    Only for an entry made from one picked event, in a diary that can be changed, when no
    rule (on or off) matches the event. *entry* has its events loaded.
    """
    if entry.creation_source != "calendar_pick" or len(entry.events) != 1:
        return None
    payload = entry.events[0].payload or {}
    title = tidy(str(payload.get("summary") or ""))
    if not title or await is_diary_read_only(db, diary):
        return None
    conditions = await db.execute(
        select(AutoCreationRule.condition).where(AutoCreationRule.diary_id == diary.id)
    )
    if any(match_event(condition, payload) for condition in conditions.scalars()):
        return None
    return title
