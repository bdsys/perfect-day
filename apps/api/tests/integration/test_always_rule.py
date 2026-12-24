"""After a manual pick: whether to ask "Always add ...?", and the rule a Yes makes."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.orm import selectinload
from structlog.testing import capture_logs

from app.models import AutoCreationRule, Diary, Entry, Event
from app.services.always_rule import always_condition, make_always_rule
from app.workers import tasks
from tests.fixtures.factories import make_event
from tests.integration.sharing_helpers import (
    accept,
    invite,
    make_shared_diary,
    register,
    set_tier,
)

OPTIONS = {"recurring": "per_instance", "multi_day": "per_day"}
OWNER = "always@example.com"


def leaf(value: str, field: str = "title", op: str = "equals") -> dict:
    return {"field": field, "op": op, "value": value}


@pytest.fixture(autouse=True)
def no_drafts(client):
    """Drafts are not queued."""
    with (
        patch("app.routers.v1.calendar_events.enqueue_entry_draft", AsyncMock()),
        patch("app.workers.tasks.generate_entry_draft"),
    ):
        yield


@pytest.fixture
async def mine(client) -> tuple[dict, uuid.UUID]:
    """An owner's login and their diary."""
    auth, diary_id = await make_shared_diary(client, OWNER)
    return auth, uuid.UUID(diary_id)


async def add_event(db, diary_id, **payload):
    """A calendar event that is over."""
    return await make_event(
        db,
        diary_id=diary_id,
        payload={"start": {"dateTime": "2026-05-20T10:00:00Z"}, "end": {}, **payload},
        occurred_at=datetime(2026, 5, 20, 10, 0, tzinfo=UTC),
    )


async def pick(client, db, auth, diary_id, **payload) -> str:
    """Pick an event by hand; the new entry's id."""
    event = await add_event(db, diary_id, **(payload or {"summary": "Soccer practice"}))
    r = await client.post(
        f"/v1/diaries/{diary_id}/entries/from-event",
        json={"event_id": str(event.id)},
        headers=auth,
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def add_rule(db, diary_id, condition, **extra) -> AutoCreationRule:
    rule = AutoCreationRule(
        diary_id=diary_id, name="R", condition=condition, options=OPTIONS, **extra
    )
    db.add(rule)
    await db.commit()
    return rule


async def asked(client, auth, entry_id):
    r = await client.get(f"/v1/entries/{entry_id}/always-rule", headers=auth)
    assert r.status_code == 200, r.text
    assert set(r.json()) == {"title"}
    return r.json()["title"]


async def unaskable(client, db, auth, diary_id, case) -> str:
    """An entry there is nothing to ask about."""
    titles = {"empty": {"summary": ""}, "spaces": {"summary": "  \t "}, "none": {"location": "x"}}
    entry_id = await pick(client, db, auth, diary_id, **titles.get(case, {}))
    if case == "rule_on":
        await add_rule(db, diary_id, leaf("SOCCER  practice"))
    elif case == "rule_off":
        # Off, and the very rule a Yes would make (once made and turned off).
        await add_rule(db, diary_id, always_condition("soccer  PRACTICE"), enabled=False)
    elif case == "rule_off_bare":
        await add_rule(db, diary_id, leaf("Soccer practice"), enabled=False)
    elif case == "description":
        entry_id = await pick(client, db, auth, diary_id, summary="Swim", description="Emma's")
        await add_rule(db, diary_id, leaf("Emma", "description", "contains_word"))
    elif case in ("rule", "manual"):
        await db.execute(
            update(Entry).where(Entry.id == uuid.UUID(entry_id)).values(creation_source=case)
        )
        await db.commit()
    elif case == "no_event":
        await db.execute(
            update(Event).where(Event.entry_id == uuid.UUID(entry_id)).values(entry_id=None)
        )
        await db.commit()
    elif case == "two_events":
        entry = await db.get(Entry, uuid.UUID(entry_id))
        await make_event(db, entry=entry, payload={"summary": "Soccer practice"})
    return entry_id


UNASKABLE = [
    "empty",
    "spaces",
    "none",
    "rule_on",
    "rule_off",
    "rule_off_bare",
    "description",
    "rule",
    "manual",
    "no_event",
    "two_events",
]


async def read_only_entry(client, db, auth) -> str:
    """A picked entry in a second diary whose owner went back to Free."""
    await set_tier(OWNER, "plus")
    r = await client.post("/v1/diaries", json={"name": "B", "timezone": "UTC"}, headers=auth)
    entry_id = await pick(client, db, auth, uuid.UUID(r.json()["id"]))
    await set_tier(OWNER, "free")
    return entry_id


class TestAsk:
    async def test_asks_about_a_picked_event(self, client, db_session, mine):
        entry_id = await pick(client, db_session, *mine, summary="  Soccer   practice ")
        assert await asked(client, mine[0], entry_id) == "Soccer practice"

    @pytest.mark.parametrize("case", UNASKABLE)
    async def test_does_not_ask(self, client, db_session, mine, case):
        entry_id = await unaskable(client, db_session, *mine, case)
        assert await asked(client, mine[0], entry_id) is None

    async def test_a_rule_for_another_title_still_asks(self, client, db_session, mine):
        await add_rule(db_session, mine[1], leaf("Dentist"))
        entry_id = await pick(client, db_session, *mine)
        assert await asked(client, mine[0], entry_id) == "Soccer practice"

    @pytest.mark.parametrize(
        ("condition", "source"),
        [
            (leaf("soccer", op="contains"), "user"),
            # The name rule, switched off on the new diary page (row 80).
            (leaf("Soccer", op="contains_word"), "auto_name"),
            (
                {"op": "OR", "children": [leaf("Soccer practice"), leaf("Dentist")]},
                "user",
            ),
            ({"op": "AND", "children": [leaf("Soccer practice", op="contains")]}, "user"),
        ],
    )
    async def test_an_off_rule_that_is_not_the_same_still_asks(
        self, client, db_session, mine, condition, source
    ):
        await add_rule(db_session, mine[1], condition, enabled=False, source=source)
        entry_id = await pick(client, db_session, *mine)
        assert await asked(client, mine[0], entry_id) == "Soccer practice"
        assert (await say_yes(client, mine[0], entry_id)).status_code == 201

    async def test_a_rule_in_another_diary_still_asks(self, client, db_session, mine):
        _, other = await make_shared_diary(client, "always-other@example.com")
        await add_rule(db_session, uuid.UUID(other), leaf("Soccer practice"))
        entry_id = await pick(client, db_session, *mine)
        assert await asked(client, mine[0], entry_id) == "Soccer practice"

    async def test_a_read_only_diary_does_not_ask(self, client, db_session, mine):
        entry_id = await read_only_entry(client, db_session, mine[0])
        assert await asked(client, mine[0], entry_id) is None


async def say_yes(client, auth, entry_id, title="Soccer practice"):
    return await client.post(
        f"/v1/entries/{entry_id}/always-rule", json={"title": title}, headers=auth
    )


async def rules(client, auth, diary_id) -> list[dict]:
    return (await client.get(f"/v1/diaries/{diary_id}/rules", headers=auth)).json()


class TestYes:
    async def test_yes_makes_the_rule(self, client, db_session, mine):
        entry_id = await pick(client, db_session, *mine, summary=" Soccer  practice")
        r = await say_yes(client, mine[0], entry_id)
        assert r.status_code == 201, r.text
        [rule] = await rules(client, *mine)
        assert rule == r.json()
        assert rule["name"] == "Events called Soccer practice"
        # a group, as the rule form makes: its Edit page can add conditions
        assert rule["condition"] == {"op": "AND", "children": [leaf("Soccer practice")]}
        assert rule["options"] == OPTIONS
        assert rule["enabled"] is True
        assert rule["source"] == "auto_learned"
        assert rule["conditions_edited"] is False
        assert await asked(client, mine[0], entry_id) is None

    async def test_the_next_one_becomes_a_draft(self, client, db_session, mine):
        auth, diary_id = mine
        over = datetime.now(tz=UTC) - timedelta(hours=2)

        async def event(title, days_ago=0, **extra) -> uuid.UUID:
            # Each on its own day: two of one title at one time are one happening (row 101).
            start = over - timedelta(days=days_ago)
            made = await make_event(
                db_session,
                diary_id=diary_id,
                payload={"summary": title, "start": {"dateTime": start.isoformat()}, "end": {}},
                occurred_at=start,
                ends_at=start,
                **extra,
            )
            return made.id

        entry_id = await pick(client, db_session, auth, diary_id)
        checked = await event("Soccer practice", days_ago=7, rules_evaluated_at=over)
        assert (await say_yes(client, auth, entry_id)).status_code == 201
        following = await event("soccer practice")
        away = await event("Soccer practice (away)")
        await tasks.evaluate_due_events(diary_id)
        found = await db_session.execute(
            select(Event.id).where(
                Event.id.in_([checked, following, away]), Event.entry_id.is_not(None)
            )
        )
        assert list(found.scalars()) == [following]

    async def test_two_taps_make_one_rule(self, client, db_session, db_engine, mine):
        """The second tap waits for the first to be saved, then gets its rule."""
        entry_id = uuid.UUID(await pick(client, db_session, *mine))
        factory = async_sessionmaker(db_engine, expire_on_commit=False)

        async def tap(db) -> AutoCreationRule | None:
            entry = await db.get(Entry, entry_id, options=[selectinload(Entry.events)])
            diary = await db.get(Diary, mine[1])
            rule = await make_always_rule(db, entry, diary, "Soccer practice")
            await db.flush()
            return rule

        async with factory() as first, factory() as second:
            made = await tap(first)
            waiting = asyncio.create_task(tap(second))
            await asyncio.sleep(0.5)
            assert not waiting.done()
            await first.commit()
            assert (await waiting).id == made.id
            await second.commit()
        assert len(await rules(client, *mine)) == 1

    async def test_a_repeat_returns_the_same_rule(self, client, db_session, mine):
        entry_id = await pick(client, db_session, *mine)
        first = await say_yes(client, mine[0], entry_id)
        again = await say_yes(client, mine[0], entry_id)
        assert again.status_code == 201
        assert again.json() == first.json()

    async def test_the_same_title_in_two_diaries_makes_two_rules(self, client, db_session, mine):
        first = await say_yes(client, mine[0], await pick(client, db_session, *mine))
        other, other_diary = await make_shared_diary(client, "always-two@example.com")
        entry_id = await pick(client, db_session, other, uuid.UUID(other_diary))
        second = await say_yes(client, other, entry_id)
        assert second.status_code == 201
        assert second.json()["diary_id"] == other_diary
        assert second.json()["id"] != first.json()["id"]

    async def test_a_rule_the_owner_wrote_is_not_returned(self, client, db_session, mine):
        entry_id = await pick(client, db_session, *mine)
        await add_rule(db_session, mine[1], always_condition("Soccer practice"))
        assert (await say_yes(client, mine[0], entry_id)).status_code == 409

    async def test_a_repeat_after_it_was_turned_off_is_not_offered(
        self, client, db_session, mine
    ):
        entry_id = await pick(client, db_session, *mine)
        rule = (await say_yes(client, mine[0], entry_id)).json()
        await client.patch(f"/v1/rules/{rule['id']}", json={"enabled": False}, headers=mine[0])
        assert (await say_yes(client, mine[0], entry_id)).status_code == 409

    async def test_a_renamed_event_is_not_offered(self, client, db_session, mine):
        entry_id = await pick(client, db_session, *mine)
        await db_session.execute(
            update(Event)
            .where(Event.entry_id == uuid.UUID(entry_id))
            .values(payload={"summary": "Soccer game", "visibility": "default"})
        )
        await db_session.commit()
        r = await say_yes(client, mine[0], entry_id)
        assert (r.status_code, r.json()["error"]["message"]) == (409, "not_offered")
        assert await rules(client, *mine) == []
        assert await asked(client, mine[0], entry_id) == "Soccer game"

    @pytest.mark.parametrize("case", UNASKABLE)
    async def test_not_offered(self, client, db_session, mine, case):
        entry_id = await unaskable(client, db_session, *mine, case)
        before = await rules(client, *mine)
        shown = {"description": "Swim", "empty": "", "spaces": " ", "none": ""}
        r = await say_yes(client, mine[0], entry_id, shown.get(case, "Soccer practice"))
        assert (r.status_code, r.json()["error"]["message"]) == (409, "not_offered")
        assert await rules(client, *mine) == before

    async def test_a_read_only_diary_is_refused(self, client, db_session, mine):
        entry_id = await read_only_entry(client, db_session, mine[0])
        r = await say_yes(client, mine[0], entry_id)
        assert r.status_code == 403
        assert r.json()["detail"]["code"] == "tier_limit"

    async def test_no_title_in_logs(self, client, db_session, mine, caplog):
        entry_id = await pick(client, db_session, *mine)
        with capture_logs() as logs, caplog.at_level("DEBUG"):
            assert (await say_yes(client, mine[0], entry_id)).status_code == 201
        ours = [r for r in caplog.records if not r.name.startswith(("sqlalchemy", "aiosqlite"))]
        assert "Soccer" not in str(logs) + " ".join(r.getMessage() for r in ours)


@pytest.mark.parametrize("method", ["GET", "POST"])
class TestOwnerOnly:
    async def _call(self, client, method, entry_id, auth=None):
        body = {"json": {"title": "Soccer practice"}} if method == "POST" else {}
        url = f"/v1/entries/{entry_id}/always-rule"
        return (await client.request(method, url, headers=auth or {}, **body)).status_code

    async def test_an_editor_is_refused(self, client, db_session, mine, method):
        await set_tier(OWNER, "family")
        entry_id = await pick(client, db_session, *mine)
        editor = await register(client, "always-editor@example.com")
        sent = await invite(client, mine[0], str(mine[1]), "always-editor@example.com", "editor")
        assert (await accept(client, editor, sent["token"])).status_code == 200
        assert (await client.get(f"/v1/entries/{entry_id}", headers=editor)).status_code == 200
        assert await self._call(client, method, entry_id, editor) == 403

    async def test_a_stranger_and_nobody(self, client, db_session, mine, method):
        entry_id = await pick(client, db_session, *mine)
        stranger = await register(client, "always-stranger@example.com")
        assert await self._call(client, method, entry_id, stranger) == 404
        assert await self._call(client, method, entry_id) == 401

    async def test_a_deleted_entry(self, client, db_session, mine, method):
        entry_id = await pick(client, db_session, *mine)
        assert (
            await client.delete(f"/v1/entries/{entry_id}", headers=mine[0])
        ).status_code == 204
        assert await self._call(client, method, entry_id, mine[0]) == 404

    async def test_a_deleted_diary(self, client, db_session, mine, method):
        entry_id = await pick(client, db_session, *mine)
        await db_session.execute(
            update(Diary).where(Diary.id == mine[1]).values(deleted_at=datetime.now(tz=UTC))
        )
        await db_session.commit()
        assert await self._call(client, method, entry_id, mine[0]) == 404
