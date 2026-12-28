"""Rule suggestions: what is sent to the AI, the endpoints, and the daily count."""

from __future__ import annotations

import asyncio
import json
import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import structlog
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker
from structlog.testing import capture_logs

from app.core.dependencies import get_redis
from app.models import AiCall, AutoCreationRule, Diary, Entry, User
from app.routers.v1 import rules as rules_router
from app.services import rule_suggestions
from app.services.rule_suggestions import count_published, load_input
from app.workers.llm_providers import (
    LLMPermanentError,
    LLMResult,
    LLMTransientError,
    LLMUnusableResponseError,
)
from tests.fixtures.factories import make_event
from tests.integration.sharing_helpers import (
    accept,
    invite,
    make_shared_diary,
    register,
    set_tier,
)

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

    data = await load_input(db_session, diary_id, NOW, "UTC")
    assert data.sent == [{"summary": "Soccer practice", "location": "Riverside Park"}]
    assert data.published == 1


async def test_perfect_days_own_private_links_are_not_sent(client, db_session, mine):
    # Row 107: an invitation's link in a place never reaches the AI.
    auth, diary_id = mine
    link = "https://perfectday.andrewlass.com/p/SecretTok123"
    await publish(db_session, diary_id, f"Party {link}", f"Jump Zone {link}")
    data = await load_input(db_session, diary_id, NOW, "UTC")
    assert data.sent == [{"summary": "Party", "location": "Jump Zone"}]


async def test_pairs_are_distinct_newest_first_and_cut(client, db_session, mine):
    _, diary_id = mine
    entry = await add_entry(db_session, diary_id)
    for i in range(101):
        await add_event(db_session, diary_id, f"Event {i}", entry=entry, days_ago=200 - i)
    await add_event(db_session, diary_id, " Event   100 ", entry=entry, days_ago=1)
    await add_event(db_session, diary_id, "  ", "", entry=entry, days_ago=2)
    await add_event(db_session, diary_id, "x" * 300, "y" * 300, entry=entry, days_ago=3)

    data = await load_input(db_session, diary_id, NOW, "UTC")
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
    assert len((await load_input(db_session, diary_id, NOW, "UTC")).sent) == 2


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
    data = await load_input(db_session, diary_id, NOW, "UTC")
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
    data = await load_input(db_session, diary_id, NOW, "UTC")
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


async def test_rules_that_are_off_are_kept_apart(client, db_session, mine):
    _, diary_id = mine
    on = {"field": "title", "op": "equals", "value": "On"}
    off = {"field": "title", "op": "equals", "value": "Off"}
    await add_rule(db_session, diary_id, on)
    await add_rule(db_session, diary_id, off, enabled=False)
    data = await load_input(db_session, diary_id, NOW, "UTC")
    assert (data.conditions, data.off_conditions) == ([on], [off])


def leaf(field: str, op: str, value: str) -> dict:
    return {"op": "AND", "children": [{"field": field, "op": op, "value": value}]}


async def test_events_a_rule_already_catches_are_not_sent(client, db_session, mine):
    _, diary_id = mine
    await add_rule(db_session, diary_id, leaf("title", "contains_word", "soccer"))
    await add_rule(db_session, diary_id, leaf("description", "contains", "with emma"))
    guest = leaf("attendee_email", "equals", "coach@example.com")
    await add_rule(db_session, diary_id, guest, source="auto_name")
    await add_rule(db_session, diary_id, leaf("title", "equals", "Swim"), enabled=False)
    await publish(db_session, diary_id, "Soccer practice")
    await publish(db_session, diary_id, "Zoo", more={"description": "Going with Emma"})
    await publish(
        db_session, diary_id, "Piano", more={"attendees": [{"email": "coach@example.com"}]}
    )
    await publish(db_session, diary_id, "Swim", days_ago=2)
    await publish(db_session, diary_id, "Hike", days_ago=3)

    data = await load_input(db_session, diary_id, NOW, "UTC")
    assert titles(data) == ["Swim", "Hike"]
    assert data.published == 5


async def test_a_pair_is_sent_when_only_some_of_its_events_are_caught(client, db_session, mine):
    _, diary_id = mine
    await add_rule(db_session, diary_id, leaf("description", "contains", "emma"))
    await publish(db_session, diary_id, "Zoo", more={"description": "Emma"})
    await publish(db_session, diary_id, "Zoo", days_ago=2)
    assert titles(await load_input(db_session, diary_id, NOW, "UTC")) == ["Zoo"]


async def test_caught_events_do_not_use_up_the_hundred(client, db_session, mine):
    _, diary_id = mine
    await add_rule(db_session, diary_id, leaf("title", "contains_word", "Soccer"))
    entry = await add_entry(db_session, diary_id)
    for i in range(101):
        await add_event(db_session, diary_id, f"Soccer {i}", entry=entry, days_ago=1 + i / 100)
    await add_event(db_session, diary_id, "Hike", entry=entry, days_ago=50)
    assert titles(await load_input(db_session, diary_id, NOW, "UTC")) == ["Hike"]


async def test_input_of_an_empty_diary(client, db_session, mine):
    _, diary_id = mine
    assert (await db_session.get(Diary, diary_id)) is not None
    data = await load_input(db_session, diary_id, NOW, "UTC")
    assert (data.published, data.sent, data.recent) == (0, [], [])
    assert (data.conditions, data.off_conditions) == ([], [])


# --- the endpoints ---


SWIM = {"field": "title", "op": "equals", "value": "Swim"}
GOOD = json.dumps({"suggestions": [SWIM]})


class FakeProvider:
    """Stands in for an AI. *answer* is the reply, an error to raise, or a function to call."""

    def __init__(self, answer=GOOD, name="anthropic"):
        self.name = name
        self.answer = answer
        self.calls: list[tuple] = []

    def is_configured(self) -> bool:
        return True

    async def generate(self, system, diary_context, entry_data) -> LLMResult:
        self.calls.append((system, diary_context, entry_data))
        answer = self.answer
        if callable(answer):
            answer = await answer()
        if isinstance(answer, Exception):
            raise answer
        return LLMResult(raw_text=answer, input_tokens=11, output_tokens=22, model="fake-1")


async def hang():
    await asyncio.sleep(30)


@pytest.fixture(autouse=True)
def ai(monkeypatch) -> list[FakeProvider]:
    """The AI providers, in order. No test here can reach a real one."""
    chain = [FakeProvider()]


    async def provider_chain(**_):
        return chain

    monkeypatch.setattr(rule_suggestions, "provider_chain", provider_chain)
    return chain


@pytest.fixture
async def ready(client, db_session, mine) -> tuple[dict, uuid.UUID]:
    """A diary with three published entries."""
    await publish(db_session, mine[1], "Soccer practice", "Riverside Park", days_ago=3)
    await publish(db_session, mine[1], "Soccer game", "North Field", days_ago=2)
    await publish(db_session, mine[1], "Swim", "City Pool", days_ago=1)
    return mine


def url(diary_id) -> str:
    return f"/v1/diaries/{diary_id}/rules/suggestions"


async def tries(db, email: str = OWNER) -> int:
    owner_id = (await db.execute(select(User.id).where(User.email == email))).scalar_one()
    keys = await get_redis().keys(f"rule_suggestions:{owner_id}:*")
    return sum([int(await get_redis().get(k)) for k in keys])


async def rule_count(db) -> int:
    return (await db.execute(select(func.count(AutoCreationRule.id)))).scalar_one()


class TestReady:
    async def test_needs_three(self, client, db_session, mine):
        for i in range(3):
            got = await client.get(url(mine[1]), headers=mine[0])
            assert (got.status_code, got.json()) == (200, {"ready": False})
            await publish(db_session, mine[1], f"E{i}")
        got = await client.get(url(mine[1]), headers=mine[0])
        assert got.json() == {"ready": True}


class TestSuggest:
    async def test_returns_suggestions_and_saves_nothing(self, client, db_session, ready):
        r = await client.post(url(ready[1]), headers=ready[0])
        assert r.status_code == 200, r.text
        (s,) = r.json()["suggestions"]
        day = (NOW - timedelta(days=1, hours=1)).date().isoformat()
        assert s == {
            "name": "Events called Swim",
            "condition": {"op": "AND", "children": [SWIM]},
            "matched_count": 1,
            "examples": [{"summary": "Swim", "date": day, "location": "City Pool"}],
        }
        assert await rule_count(db_session) == 0

    async def test_nothing_is_sent_without_the_tap(self, client, ready, ai):
        auth, diary_id = ready
        assert (await client.get(f"/v1/diaries/{diary_id}/rules", headers=auth)).status_code == 200
        assert (await client.get(url(diary_id), headers=auth)).status_code == 200
        body = {"name": "R", "condition": SWIM}
        r = await client.post(f"/v1/diaries/{diary_id}/rules", json=body, headers=auth)
        assert r.status_code == 201
        assert ai[0].calls == []

    async def test_request_holds_only_titles_and_places(self, client, db_session, ready, ai):
        _, diary_id = ready
        await db_session.execute(
            update(Diary).where(Diary.id == diary_id).values(subject_name="ChildName", name="DName")
        )
        entry = await add_entry(db_session, diary_id, title="EntryTitle", body_markdown="EntryText")
        more = {
            "description": "SecretDescription",
            "attendees": [{"email": "guest@example.com", "displayName": "GuestName"}],
        }
        await add_event(db_session, diary_id, "Piano", "Music Hall", entry=entry, more=more)
        rule = await add_rule(db_session, diary_id, {**SWIM, "value": "RuleValue"})
        rule.name = "RuleName"
        await db_session.commit()

        assert (await client.post(url(diary_id), headers=ready[0])).status_code == 200
        (call,) = ai[0].calls
        sent = "\n".join(call)
        for wanted in ("Piano", "Music Hall", "Swim", "City Pool"):
            assert wanted in sent
        for private in (
            "ChildName", "DName", "EntryTitle", "EntryText", "SecretDescription",
            "guest@example.com", "GuestName", "RuleValue", "RuleName", OWNER,
        ):  # fmt: skip
            assert private not in sent

    async def test_too_few_entries(self, client, db_session, mine, ai):
        await publish(db_session, mine[1], "Swim")
        r = await client.post(url(mine[1]), headers=mine[0])
        assert r.status_code == 409
        assert r.json()["detail"]["code"] == "not_enough_entries"
        assert ai[0].calls == []
        assert await tries(db_session) == 0

    async def test_no_titles_or_places(self, client, db_session, mine, ai):
        for _ in range(3):
            await publish(db_session, mine[1], "")
        r = await client.post(url(mine[1]), headers=mine[0])
        assert (r.status_code, r.json()) == (200, {"suggestions": []})
        assert ai[0].calls == []
        assert await tries(db_session) == 0

    async def test_no_recent_events(self, client, db_session, mine, ai):
        """Every suggestion would be dropped, so nothing is sent."""
        for title in ("A1", "B2", "C3"):
            await publish(db_session, mine[1], title, days_ago=200)
        r = await client.post(url(mine[1]), headers=mine[0])
        assert (r.status_code, r.json()) == (200, {"suggestions": []})
        assert ai[0].calls == []
        assert await tries(db_session) == 0

    async def test_rules_already_catch_everything(self, client, db_session, ready, ai):
        """Nothing is left to learn from, so nothing is sent and no try is used."""
        await add_rule(db_session, ready[1], leaf("title", "not_contains", "zzzz"))
        r = await client.post(url(ready[1]), headers=ready[0])
        assert (r.status_code, r.json()) == (200, {"suggestions": []})
        assert ai[0].calls == []
        assert await tries(db_session) == 0

    async def test_the_reply_is_checked_off_the_event_loop(self, client, ready, monkeypatch):
        """Matching thousands of events must not hold up other people's requests."""
        real, threads = rule_suggestions.check_reply, []

        def spy(raw, data):
            threads.append(threading.current_thread())
            return real(raw, data)

        monkeypatch.setattr(rule_suggestions, "check_reply", spy)
        r = await client.post(url(ready[1]), headers=ready[0])
        assert len(r.json()["suggestions"]) == 1
        assert threads[0] is not threading.current_thread()

    async def test_no_database_connection_while_waiting(self, client, ready, ai):
        import app.core.database as db_module

        out: list[int] = []

        async def look():
            out.append(db_module.get_engine().pool.checkedout())
            return GOOD

        ai[0].answer = look
        assert (await client.post(url(ready[1]), headers=ready[0])).status_code == 200
        assert out == [0]


@pytest.mark.parametrize("method", ["GET", "POST"])
class TestOwnerOnly:
    async def test_no_login(self, client, ready, method):
        assert (await client.request(method, url(ready[1]))).status_code == 401

    async def test_stranger(self, client, ready, ai, method):
        auth = await register(client, "stranger@example.com")
        assert (await client.request(method, url(ready[1]), headers=auth)).status_code == 404
        assert ai[0].calls == []

    @pytest.mark.parametrize("role", ["viewer", "editor"])
    async def test_shared_with(self, client, ready, ai, method, role):
        auth, diary_id = ready
        await set_tier(OWNER, "family")
        email = f"{role}@example.com"
        theirs = await register(client, email)
        sent = await invite(client, auth, diary_id, email, role)
        assert (await accept(client, theirs, sent["token"])).status_code == 200
        assert (await client.request(method, url(diary_id), headers=theirs)).status_code == 403
        assert ai[0].calls == []


async def test_rule_suggestions_need_the_agreement(client, db_session, ready, ai):
    """Row 112: nothing is loaded or sent until the owner has agreed to the AI."""
    await db_session.execute(
        update(User).where(User.email == OWNER).values(ai_agreed_at=None, ai_agreement_version=None)
    )
    await db_session.commit()
    r = await client.post(url(ready[1]), headers=ready[0])
    assert r.status_code == 403, r.text  # before the route's own 409 (row 133)
    assert r.json()["error"]["code"] == "agreement_required"
    assert ai[0].calls == []
    assert await tries(db_session) == 0


async def test_read_only_diary(client, db_session, mine, ai):
    r = await client.post("/v1/diaries", json={"name": "B", "timezone": "UTC"}, headers=mine[0])
    second = uuid.UUID(r.json()["id"])
    for i in range(3):
        await publish(db_session, second, f"E{i}")
    await set_tier(OWNER, "free")
    r = await client.post(url(second), headers=mine[0])
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "tier_limit"
    assert ai[0].calls == []


class TestTries:
    async def test_five_a_day(self, client, db_session, ready, ai, monkeypatch):
        auth, diary_id = ready
        for _ in range(5):
            assert (await client.post(url(diary_id), headers=auth)).status_code == 200
        for _ in range(2):
            r = await client.post(url(diary_id), headers=auth)
            assert r.status_code == 429
            assert r.json()["detail"]["code"] == "suggestion_limit"
        assert len(ai[0].calls) == 5
        assert await tries(db_session) == 5

        # A second diary of the same owner shares the count.
        r = await client.post("/v1/diaries", json={"name": "B", "timezone": "UTC"}, headers=auth)
        second = uuid.UUID(r.json()["id"])
        for title in ("A", "Swim", "C"):
            await publish(db_session, second, title)
        assert (await client.post(url(second), headers=auth)).status_code == 429

        # Another owner doesn't.
        theirs, other = await make_shared_diary(client, "other@example.com")
        for title in ("A", "Swim", "C"):
            await publish(db_session, uuid.UUID(other), title)
        assert (await client.post(url(other), headers=theirs)).status_code == 200

        # The next UTC day starts again.
        tomorrow = datetime.now(tz=UTC) + timedelta(days=1)

        class Tomorrow(datetime):
            @classmethod
            def now(cls, tz=None):
                return tomorrow

        monkeypatch.setattr(rules_router, "datetime", Tomorrow)
        assert (await client.post(url(diary_id), headers=auth)).status_code == 200

    @pytest.mark.parametrize("redis_up", [True, False])
    async def test_no_events_are_loaded_without_a_try(self, client, ready, monkeypatch, redis_up):
        for _ in range(5):
            await client.post(url(ready[1]), headers=ready[0])
        loaded = []

        async def spy(*args):
            loaded.append(args)
            return await load_input(*args)

        monkeypatch.setattr(rules_router, "load_input", spy)
        if not redis_up:

            class Down:
                async def get(self, key):
                    raise RedisConnectionError

            monkeypatch.setattr(rule_suggestions, "get_redis", Down)
        r = await client.post(url(ready[1]), headers=ready[0])
        assert r.status_code == (429 if redis_up else 502)
        assert loaded == []

    async def test_the_count_goes_away_by_itself(self, client, db_session, ready):
        await client.post(url(ready[1]), headers=ready[0])
        (key,) = [
            k
            async for k in get_redis().scan_iter("rule_suggestions:*")
            if await owns(k, db_session)
        ]
        assert 86400 < await get_redis().ttl(key) <= 2 * 86400

    async def test_two_at_once_on_the_last_try(self, client, db_session, ready, ai):
        auth, diary_id = ready
        for _ in range(4):
            await client.post(url(diary_id), headers=auth)

        async def slow():
            await asyncio.sleep(0.3)
            return GOOD

        ai[0].answer = slow
        got = await asyncio.gather(*[client.post(url(diary_id), headers=auth) for _ in range(2)])
        assert sorted(r.status_code for r in got) == [200, 429]
        assert await tries(db_session) == 5

    @pytest.mark.parametrize(
        "error", [LLMTransientError("x"), LLMPermanentError("x"), RuntimeError("x")]
    )
    async def test_an_outage_is_not_counted(self, client, db_session, ready, ai, error):
        ai[:] = [FakeProvider(error), FakeProvider(error, "gemini")]
        r = await client.post(url(ready[1]), headers=ready[0])
        assert r.status_code == 502
        assert r.json()["detail"]["code"] == "suggestions_failed"
        assert [len(p.calls) for p in ai] == [1, 1]
        assert await tries(db_session) == 0

    async def test_no_ai_set_up(self, client, db_session, ready, ai):
        ai[:] = []
        assert (await client.post(url(ready[1]), headers=ready[0])).status_code == 502
        assert await tries(db_session) == 0

    async def test_gemini_is_used_when_anthropic_fails(self, client, db_session, ready, ai):
        ai[:] = [FakeProvider(LLMTransientError("x")), FakeProvider(name="gemini")]
        r = await client.post(url(ready[1]), headers=ready[0])
        assert len(r.json()["suggestions"]) == 1
        assert await tries(db_session) == 1

    async def test_a_hung_first_provider_leaves_time_for_gemini(
        self, client, ready, ai, monkeypatch
    ):
        monkeypatch.setattr(rule_suggestions, "FIRST_PROVIDER_SECONDS", 0.2)
        ai[:] = [FakeProvider(hang), FakeProvider(name="gemini")]
        r = await client.post(url(ready[1]), headers=ready[0])
        assert (r.status_code, len(r.json()["suggestions"])) == (200, 1)

    async def test_a_provider_on_its_own_gets_the_whole_time(self, client, ready, ai, monkeypatch):
        monkeypatch.setattr(rule_suggestions, "FIRST_PROVIDER_SECONDS", 0.1)

        async def slow():
            await asyncio.sleep(0.4)
            return GOOD

        ai[:] = [FakeProvider(slow)]
        assert (await client.post(url(ready[1]), headers=ready[0])).status_code == 200

    async def test_all_hung_is_502_in_time(self, client, db_session, ready, ai, monkeypatch):
        monkeypatch.setattr(rule_suggestions, "FIRST_PROVIDER_SECONDS", 0.2)
        monkeypatch.setattr(rule_suggestions, "TOTAL_SECONDS", 0.5)
        ai[:] = [FakeProvider(hang), FakeProvider(hang, "gemini")]
        async with asyncio.timeout(5):
            r = await client.post(url(ready[1]), headers=ready[0])
        assert r.status_code == 502
        assert await tries(db_session) == 0

    def test_the_limits(self):
        assert rule_suggestions.TOTAL_SECONDS == 60
        assert rule_suggestions.FIRST_PROVIDER_SECONDS == 40
        assert rule_suggestions.TRIES_PER_DAY == 5

    async def test_a_bad_answer_is_counted(self, client, db_session, ready, ai):
        ai[:] = [FakeProvider("no rules today"), FakeProvider(name="gemini")]
        r = await client.post(url(ready[1]), headers=ready[0])
        assert r.status_code == 502
        assert r.json()["detail"]["code"] == "suggestions_failed"
        assert ai[1].calls == []
        assert await tries(db_session) == 1

    async def test_an_empty_answer_is_counted(self, client, db_session, ready, ai):
        ai[0].answer = '{"suggestions": []}'
        r = await client.post(url(ready[1]), headers=ready[0])
        assert (r.status_code, r.json()) == (200, {"suggestions": []})
        assert await tries(db_session) == 1

    async def test_a_declined_answer_is_counted(self, client, db_session, ready, ai):
        ai[:] = [FakeProvider(LLMUnusableResponseError("x")), FakeProvider(name="gemini")]
        assert (await client.post(url(ready[1]), headers=ready[0])).status_code == 502
        assert ai[1].calls == []
        assert await tries(db_session) == 1

    async def test_redis_down_is_502_and_no_call(self, client, ready, ai, monkeypatch):
        def down():
            raise RedisConnectionError("down")

        monkeypatch.setattr(rule_suggestions, "get_redis", down)
        r = await client.post(url(ready[1]), headers=ready[0])
        assert r.status_code == 502
        assert ai[0].calls == []

    async def test_redis_goes_down_during_an_outage(self, client, ready, ai, monkeypatch):
        def broken():
            raise RedisConnectionError("down")

        async def outage():
            monkeypatch.setattr(rule_suggestions, "get_redis", broken)
            raise LLMTransientError("x")

        ai[0].answer = outage
        assert (await client.post(url(ready[1]), headers=ready[0])).status_code == 502


async def owns(key: str, db) -> bool:
    ids = (await db.execute(select(User.id))).scalars()
    return any(str(i) in key for i in ids)


@pytest.fixture
def fresh_log(monkeypatch):
    """A logger capture_logs can see: the module's own is cached by the first test to log."""
    monkeypatch.setattr(rule_suggestions, "log", structlog.get_logger())


@pytest.mark.parametrize("answer", [GOOD, LLMTransientError("Soccer City Pool"), "Swim Soccer"])
async def test_logs_hold_no_titles(client, ready, ai, caplog, capfd, fresh_log, answer):
    ai[0].answer = answer
    with capture_logs() as logs, caplog.at_level("DEBUG"):
        await client.post(url(ready[1]), headers=ready[0])
    ours = [r for r in caplog.records if not r.name.startswith(("sqlalchemy", "aiosqlite"))]
    printed = capfd.readouterr()
    text = str(logs) + printed.out + printed.err
    text += " ".join(r.getMessage() + str(r.exc_info) for r in ours)
    for private in ("Soccer", "Swim", "Riverside", "City Pool"):
        assert private not in text
    assert any(e["event"].startswith("rule_suggestions") for e in logs)


async def test_tokens_and_model_are_logged(client, ready, fresh_log):
    with capture_logs() as logs:
        await client.post(url(ready[1]), headers=ready[0])
    (line,) = [e for e in logs if e["event"] == "rule_suggestions_answer"]
    assert line["model"] == "fake-1"
    assert (line["input_tokens"], line["output_tokens"], line["sent"]) == (11, 22, 3)


# --- adding a suggestion ---


class TestAdd:
    async def _add(self, client, mine, source="ai", condition=None, **extra):
        body = {"name": "R", "condition": condition or {"op": "AND", "children": [SWIM]}, **extra}
        if source is not None:
            body["source"] = source
        return await client.post(f"/v1/diaries/{mine[1]}/rules", json=body, headers=mine[0])

    async def test_ai_rule(self, client, db_session, mine):
        r = await self._add(client, mine)
        assert r.status_code == 201, r.text
        assert (r.json()["source"], r.json()["enabled"]) == ("ai", True)
        rule = (await db_session.execute(select(AutoCreationRule))).scalar_one()
        assert rule.source == "ai"

    async def test_default_is_user(self, client, mine):
        assert (await self._add(client, mine, source=None)).json()["source"] == "user"

    @pytest.mark.parametrize("source", ["auto_name", "auto_learned", "x", ""])
    async def test_other_sources_are_refused(self, client, db_session, mine, source):
        assert (await self._add(client, mine, source=source)).status_code == 422
        assert await rule_count(db_session) == 0

    async def test_a_patch_cannot_change_it(self, client, mine):
        rule = (await self._add(client, mine, source="user")).json()
        r = await client.patch(
            f"/v1/rules/{rule['id']}", json={"source": "ai", "name": "N"}, headers=mine[0]
        )
        assert (r.json()["name"], r.json()["source"]) == ("N", "user")

    async def test_the_same_ai_rule_twice_makes_one(self, client, db_session, mine):
        first = await self._add(client, mine)
        spaced = {"op": "AND", "children": [{**SWIM, "value": " Swim "}]}
        again = await self._add(client, mine, condition=spaced)
        assert again.status_code == 201
        assert again.json()["id"] == first.json()["id"]
        assert await rule_count(db_session) == 1

    async def test_one_that_was_turned_off_is_made_again(self, client, db_session, mine):
        first = (await self._add(client, mine)).json()
        await client.patch(f"/v1/rules/{first['id']}", json={"enabled": False}, headers=mine[0])
        assert (await self._add(client, mine)).json()["enabled"] is True
        assert await rule_count(db_session) == 2

    async def test_another_diary_gets_its_own(self, client, db_session, mine):
        r = await client.post("/v1/diaries", json={"name": "B", "timezone": "UTC"}, headers=mine[0])
        await self._add(client, mine)
        await self._add(client, (mine[0], r.json()["id"]))
        assert await rule_count(db_session) == 2

    async def test_the_same_user_rule_twice_still_makes_two(self, client, db_session, mine):
        await self._add(client, mine, source="user")
        await self._add(client, mine, source="user")
        assert await rule_count(db_session) == 2

    async def test_a_user_rule_is_not_taken_for_an_ai_one(self, client, db_session, mine):
        await self._add(client, mine, source="user")
        assert (await self._add(client, mine)).json()["source"] == "ai"
        assert await rule_count(db_session) == 2

    async def test_two_taps_at_once_make_one(self, client, db_session, db_engine, mine):
        """The second tap waits for the first to be saved, then gets its rule."""
        factory = async_sessionmaker(db_engine, expire_on_commit=False)
        async with factory() as first:
            await first.execute(
                select(Diary.id).where(Diary.id == mine[1]).with_for_update(key_share=True)
            )
            rule = AutoCreationRule(
                diary_id=mine[1],
                name="R",
                condition={"op": "AND", "children": [SWIM]},
                options=OPTIONS,
                source="ai",
            )
            first.add(rule)
            await first.flush()
            waiting = asyncio.create_task(self._add(client, mine))
            await asyncio.sleep(0.5)
            assert not waiting.done()
            await first.commit()
            assert (await waiting).json()["id"] == str(rule.id)
        assert await rule_count(db_session) == 1


class TestCost:
    """Row 109: every call is counted for the admin's AI costs page, never shown to users."""

    async def test_each_call_is_recorded_for_the_diary(self, client, db_session, ready, ai):
        ai.insert(0, FakeProvider(RuntimeError("down"), name="gemini"))
        r = await client.post(url(ready[1]), headers=ready[0])
        assert r.status_code == 200, r.text
        assert "cost" not in r.text

        rows = (
            (await db_session.execute(select(AiCall).order_by(AiCall.created_at)))
            .scalars()
            .all()
        )
        assert [(c.purpose, c.provider, c.outcome) for c in rows] == [
            ("rule_suggestions", "gemini", "error"),
            ("rule_suggestions", "anthropic", "answered"),
        ]
        assert {c.diary_id for c in rows} == {ready[1]}
        answered = rows[1]
        assert (answered.model, answered.input_tokens, answered.output_tokens) == ("fake-1", 11, 22)
        assert answered.cost_usd is None  # "fake-1" has no known price
        assert rows[0].cost_usd == 0
