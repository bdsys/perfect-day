"""Rule suggestions: what is sent to the AI, the endpoints, and the daily count."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.models import AutoCreationRule, Diary, Entry
from app.services.rule_suggestions import count_published, load_input
from tests.fixtures.factories import make_event
from tests.integration.sharing_helpers import make_shared_diary

OPTIONS = {"recurring": "per_instance", "multi_day": "per_day"}
OWNER = "suggest@example.com"
NOW = datetime.now(tz=UTC)


@pytest.fixture
async def mine(client) -> tuple[dict, uuid.UUID]:
    """An owner's login and their diary. Plus: some tests share it or use a second diary."""
    auth, diary_id = await make_shared_diary(client, OWNER, "plus")
    return auth, uuid.UUID(diary_id)


async def add_entry(db, diary_id, *, status="published", deleted=False, **extra) -> Entry:
    entry = Entry(
        diary_id=diary_id,
        entry_date=NOW.date(),
        status=status,
        created_by="auto",
        creation_source="rule",
        deleted_at=NOW if deleted else None,
        **extra,
    )
    db.add(entry)
    await db.commit()
    return entry


async def add_event(db, diary_id, title="", place="", *, entry=None, days_ago=1.0, **extra):
    """An hour-long event that ended *days_ago* days ago."""
    ends = NOW - timedelta(days=days_ago)
    fields = {
        "payload": {"summary": title, "location": place, **extra.pop("more", {})},
        "occurred_at": ends - timedelta(hours=1),
        "ends_at": ends,
        **extra,
    }
    return await make_event(db, diary_id=diary_id, entry=entry, **fields)


async def publish(db, diary_id, title, place="", *, days_ago=1.0, **extra):
    entry = await add_entry(db, diary_id)
    return await add_event(db, diary_id, title, place, entry=entry, days_ago=days_ago, **extra)


async def add_rule(db, diary_id, condition, **extra) -> AutoCreationRule:
    rule = AutoCreationRule(
        diary_id=diary_id, name="R", condition=condition, options=OPTIONS, **extra
    )
    db.add(rule)
    await db.commit()
    return rule


def titles(data) -> list[str]:
    return [p["summary"] for p in data.sent]


# --- what is sent ---


async def test_sends_only_published_google_events_of_this_diary(client, db_session, mine):
    auth, diary_id = mine
    r = await client.post("/v1/diaries", json={"name": "B", "timezone": "UTC"}, headers=auth)
    other = uuid.UUID(r.json()["id"])
    await publish(db_session, diary_id, "Soccer practice", "Riverside Park")
    draft = await add_entry(db_session, diary_id, status="draft")
    await add_event(db_session, diary_id, "In a draft", entry=draft)
    gone = await add_entry(db_session, diary_id, deleted=True)
    await add_event(db_session, diary_id, "Deleted", entry=gone)
    await add_event(db_session, diary_id, "Unattached")
    await publish(db_session, other, "Other diary")
    await publish(db_session, diary_id, "Not Google", source="manual")

    data = await load_input(db_session, diary_id, NOW)
    assert data.sent == [{"summary": "Soccer practice", "location": "Riverside Park"}]
    assert data.published == 1


async def test_pairs_are_distinct_newest_first_and_cut(client, db_session, mine):
    _, diary_id = mine
    entry = await add_entry(db_session, diary_id)
    for i in range(101):
        await add_event(db_session, diary_id, f"Event {i}", entry=entry, days_ago=200 - i)
    await add_event(db_session, diary_id, " Event   100 ", entry=entry, days_ago=1)
    await add_event(db_session, diary_id, "  ", "", entry=entry, days_ago=2)
    await add_event(db_session, diary_id, "x" * 300, "y" * 300, entry=entry, days_ago=3)

    data = await load_input(db_session, diary_id, NOW)
    assert len(data.sent) == 100
    assert data.sent[:3] == [
        {"summary": "Event 100", "location": ""},
        {"summary": "x" * 200, "location": "y" * 200},
        {"summary": "Event 99", "location": ""},
    ]
    assert titles(data)[-1] == "Event 2"


async def test_same_title_at_two_places_is_two_pairs(client, db_session, mine):
    _, diary_id = mine
    await publish(db_session, diary_id, "Soccer", "Riverside Park")
    await publish(db_session, diary_id, "Soccer", "North Field", days_ago=2)
    assert len((await load_input(db_session, diary_id, NOW)).sent) == 2


async def test_events_with_odd_payloads_do_not_break_it(client, db_session, mine):
    _, diary_id = mine
    entry = await add_entry(db_session, diary_id)
    await make_event(db_session, entry=entry, payload={"start": {}}, occurred_at=NOW, ends_at=NOW)
    await make_event(
        db_session,
        entry=entry,
        payload={"summary": None, "location": None},
        occurred_at=NOW,
        ends_at=NOW,
    )
    data = await load_input(db_session, diary_id, NOW)
    assert data.sent == []
    assert data.published == 1


async def test_recent_set(client, db_session, mine):
    _, diary_id = mine
    await add_event(db_session, diary_id, "89 days", days_ago=89)
    await add_event(db_session, diary_id, "91 days", days_ago=91)
    await add_event(db_session, diary_id, "Not over", days_ago=-0.01)
    await add_event(db_session, diary_id, "Started, no end", days_ago=2, ends_at=None)
    await add_event(
        db_session, diary_id, "Not started", ends_at=None, occurred_at=NOW + timedelta(hours=1)
    )
    await add_event(
        db_session, diary_id, "Began long ago", occurred_at=NOW - timedelta(days=95), ends_at=NOW
    )
    await add_event(db_session, diary_id, "Not Google", source="manual")
    await publish(db_session, diary_id, "Has an entry", days_ago=3)
    data = await load_input(db_session, diary_id, NOW)
    assert [e.payload["summary"] for e in data.recent] == [
        "Started, no end",
        "Has an entry",
        "89 days",
        "Began long ago",
    ]


async def test_published_counts_entries_not_events(client, db_session, mine):
    _, diary_id = mine
    entry = await add_entry(db_session, diary_id)
    for i in range(3):
        await add_event(db_session, diary_id, f"E{i}", entry=entry)
    await add_entry(db_session, diary_id)  # no event
    assert await count_published(db_session, diary_id) == 1
    await publish(db_session, diary_id, "Another")
    assert await count_published(db_session, diary_id) == 2


async def test_conditions_include_rules_that_are_off(client, db_session, mine):
    _, diary_id = mine
    on = {"field": "title", "op": "equals", "value": "On"}
    off = {"field": "title", "op": "equals", "value": "Off"}
    await add_rule(db_session, diary_id, on)
    await add_rule(db_session, diary_id, off, enabled=False)
    data = await load_input(db_session, diary_id, NOW)
    assert sorted(c["value"] for c in data.conditions) == ["Off", "On"]


async def test_input_of_an_empty_diary(client, db_session, mine):
    _, diary_id = mine
    assert (await db_session.get(Diary, diary_id)) is not None
    data = await load_input(db_session, diary_id, NOW)
    assert (data.published, data.sent, data.recent, data.conditions) == (0, [], [], [])
