"""The question after a manual pick: "Always add ...?"

Asked on the entry the pick opened. One tap makes a rule for that event's title.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AutoCreationRule, Diary, Entry
from app.services.private_events import is_private, is_unread
from app.services.read_only import is_diary_read_only
from app.workers.rules import match_event, same_as, tidy
from app.workers.twins import collapse


def always_condition(title: str) -> dict:
    # A group, as the rule form makes: its Edit page can add conditions to a group.
    return {"op": "AND", "children": [{"field": "title", "op": "equals", "value": title}]}


async def always_title(db: AsyncSession, entry: Entry, diary: Diary) -> str | None:
    """The title to ask about, or None when there is nothing to ask.

    Only for an entry made from one picked event, in a diary that can be changed, when no
    rule that is on matches the event and no rule that is off is the one a Yes would make.
    A rule that is off for another reason, such as a name rule switched off, still lets
    the owner be asked. *entry* has its events loaded.
    """
    # The picked event's copies came with it (row 101): together they are one event.
    picked = collapse(entry.events)
    if entry.creation_source != "calendar_pick" or len(picked) != 1:
        return None
    if any(is_private(e.payload) or is_unread(e) for e in entry.events):
        return None  # no rule takes a private event, and this may be one
    payload = picked[0].payload or {}
    title = tidy(str(payload.get("summary") or ""))
    if not title or await is_diary_read_only(db, diary):
        return None
    rules = await db.execute(
        select(AutoCreationRule.condition, AutoCreationRule.enabled).where(
            AutoCreationRule.diary_id == diary.id
        )
    )
    yes = always_condition(title)["children"][0]
    for condition, enabled in rules:
        if not enabled:
            if same_as(condition, yes):
                return None
        elif any(match_event(condition, e.payload or {}) for e in entry.events):
            return None
    return title


async def make_always_rule(
    db: AsyncSession, entry: Entry, diary: Diary, title: str
) -> AutoCreationRule | None:
    """Make the rule for the title the owner was shown, or None when it isn't offered.

    A repeated tap gets the rule the first one made. The caller commits.
    """
    title = tidy(title)
    # Row lock on the diary: two taps at once must not both make a rule.
    # FOR NO KEY UPDATE: does not wait on rows being inserted that point at the diary.
    await db.execute(select(Diary.id).where(Diary.id == diary.id).with_for_update(key_share=True))
    made = await db.execute(
        select(AutoCreationRule)
        .where(
            AutoCreationRule.diary_id == diary.id,
            AutoCreationRule.source == "auto_learned",
            AutoCreationRule.enabled.is_(True),
            AutoCreationRule.condition == always_condition(title),
        )
        .limit(1)
    )
    rule = made.scalar_one_or_none()
    if rule is not None:
        return rule
    if await always_title(db, entry, diary) != title:
        return None
    rule = AutoCreationRule(
        diary_id=diary.id,
        name=f"Events called {title}",
        enabled=True,
        condition=always_condition(title),
        options={"recurring": "per_instance", "multi_day": "per_day"},
        source="auto_learned",
    )
    db.add(rule)
    return rule
