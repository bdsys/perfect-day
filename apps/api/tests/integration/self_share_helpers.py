"""Set-up for the tests of entries that share themselves (row 169)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import select

from app.models import AutoCreationRule, Entry, EntryPhoto, EntryRuleMatch, User
from app.routers.v1.entries import ENTRY_LOADS
from app.services.self_share import SelfShareOut, states, with_sharing
from tests.fixtures.factories import make_diary, make_event, make_photo, make_user
from tests.integration.talk_helpers import share

CONDITION = {"op": "AND", "children": [{"field": "title", "op": "contains", "value": "zoo"}]}


async def make_rule(db, diary, sharing: str = "auto", *, enabled: bool = True, days_ago: float = 9):
    rule = AutoCreationRule(
        diary_id=diary.id,
        name="Zoo",
        condition=CONDITION,
        options=with_sharing({}, sharing, datetime.now(UTC) - timedelta(days=days_ago)),
        enabled=enabled,
    )
    db.add(rule)
    await db.commit()
    return rule


async def add_photo(db, entry: Entry, by: User | None) -> EntryPhoto:
    photo = await make_photo(db, user=by or await make_user(db))
    row = EntryPhoto(entry_id=entry.id, photo_id=photo.id, added_by_user_id=by.id if by else None)
    db.add(row)
    await db.commit()
    return row


async def ready_draft(db, diary, rule, by: User | None, **changes) -> Entry:
    """A draft the rule made, with everything it needs to share itself."""
    entry = Entry(
        **{
            "diary_id": diary.id,
            "entry_date": date(2026, 12, 14),
            "title": "Zoo with Grandma",
            "body_markdown": "We saw the lions.",
            "created_by": "auto",
            "creation_source": "rule",
            "body_source": "llm",
            **changes,
        }
    )
    db.add(entry)
    await db.commit()
    db.add(EntryRuleMatch(entry_id=entry.id, rule_id=rule.id))
    await make_event(db, entry=entry)
    if by is not None:
        await add_photo(db, entry, by)
    await db.commit()
    return entry


async def make_zoo(db) -> SimpleNamespace:
    """Sam's diary, which Ed edits and Mary views, an automatic rule and a draft ready to go."""
    sam = await make_user(db, display_name="Sam", subscription_tier="family")
    ed, mary = await make_user(db, display_name="Ed"), await make_user(db, display_name="Mary")
    diary = await make_diary(db, sam, name="Nora's Diary")
    await share(db, diary, ed, role="editor")
    await share(db, diary, mary)
    rule = await make_rule(db, diary)
    entry = await ready_draft(db, diary, rule, sam)
    return SimpleNamespace(sam=sam, ed=ed, mary=mary, diary=diary, rule=rule, entry=entry)


async def state_of(db, zoo, entry: Entry | None = None) -> SelfShareOut:
    wanted = (entry or zoo.entry).id
    fresh = await db.scalar(
        select(Entry)
        .options(*ENTRY_LOADS)
        .where(Entry.id == wanted)
        .execution_options(populate_existing=True)
    )
    await db.refresh(zoo.diary)
    return (await states(db, zoo.diary, [fresh]))[wanted]
