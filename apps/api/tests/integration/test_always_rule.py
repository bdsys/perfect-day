"""After a manual pick: whether to ask "Always add ...?"."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import update

from app.models import AutoCreationRule, Diary, Entry, Event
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
        await add_rule(db, diary_id, leaf("soccer", op="contains"), enabled=False)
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

    async def test_a_rule_in_another_diary_still_asks(self, client, db_session, mine):
        _, other = await make_shared_diary(client, "always-other@example.com")
        await add_rule(db_session, uuid.UUID(other), leaf("Soccer practice"))
        entry_id = await pick(client, db_session, *mine)
        assert await asked(client, mine[0], entry_id) == "Soccer practice"

    async def test_a_read_only_diary_does_not_ask(self, client, db_session, mine):
        entry_id = await read_only_entry(client, db_session, mine[0])
        assert await asked(client, mine[0], entry_id) is None


@pytest.mark.parametrize("method", ["GET"])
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
