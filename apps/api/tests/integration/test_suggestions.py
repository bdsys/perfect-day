"""The AI suggestion box (follow-up 25.3).

When an entry already has text, the AI never overwrites it: its version is
stored as a pending suggestion that the person can accept or dismiss.
Spec: docs/superpowers/specs/2026-11-11-code-review-decisions-design.md section 3.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.workers.llm as worker_llm
import app.workers.tasks as worker_tasks
from app.models import AutoCreationRule, DiaryPermission, Entry, Event, LLMGeneration
from app.workers.llm_providers import LLMPermanentError, LLMResult
from app.workers.rules import evaluate_event_against_rules
from tests.fixtures.factories import make_diary, make_entry, make_event, make_user

_PICNIC = {
    "summary": "Picnic in the park",
    "location": "",
    "description": "",
    "start": {"dateTime": "2026-05-19T12:00:00+00:00"},
    "end": {"dateTime": "2026-05-19T13:00:00+00:00"},
    "status": "confirmed",
    "attendees": [],
}


def _reply(body: str, title: str = "Picnic day", facts: list[int] | None = None) -> str:
    return json.dumps({
        "title": title,
        "title_facts_used": [],
        "body_markdown": body,
        "facts_used": [1] if facts is None else facts,
    })


def _provider(raw: str | None = None, *, fail: bool = False, before_reply=None) -> MagicMock:
    """A configured provider whose reply is *raw* (or a permanent failure)."""

    async def generate(system_prompt, diary_context, entry_data):
        if before_reply is not None:
            await before_reply()
        if fail:
            raise LLMPermanentError("mocked failure")
        return LLMResult(raw_text=raw, input_tokens=10, output_tokens=5, model="claude-opus-5-5")

    p = MagicMock()
    p.name = "anthropic"
    p.is_configured.return_value = True
    p.generate = AsyncMock(side_effect=generate)
    return p


@asynccontextmanager
async def _fake_model(db_url: str, provider: MagicMock):
    """The drafting worker uses the test database, with *provider* as the only model."""
    engine = create_async_engine(db_url)
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    @asynccontextmanager
    async def session():
        async with factory() as s:
            yield s
            await s.commit()

    gemini = MagicMock()
    gemini.name = "gemini"
    gemini.is_configured.return_value = False
    try:
        with (
            patch.object(worker_llm, "db_session", session),
            patch.object(worker_llm, "AnthropicProvider", return_value=provider),
            patch.object(worker_llm, "GeminiProvider", return_value=gemini),
            # Weather lookups are out of scope here and would call the network.
            patch("app.workers.enrichments.enrich_entry_weather", new=AsyncMock()),
            patch("app.workers.utils.db_session", session),
        ):
            yield
    finally:
        await engine.dispose()


async def _run_draft(db_url: str, entry_id: uuid.UUID, provider: MagicMock, **kwargs) -> None:
    async with _fake_model(db_url, provider):
        await worker_llm.generate_draft_for_entry(entry_id, **kwargs)


async def _reload(db: AsyncSession, entry_id: uuid.UUID) -> Entry:
    result = await db.execute(
        select(Entry).where(Entry.id == entry_id).execution_options(populate_existing=True)
    )
    return result.scalar_one()


async def _entry_with_picnic(
    db: AsyncSession, *, body: str | None, body_source: str = "llm", title: str | None = "Picnic",
    flagged: list[str] | None = None,
) -> Entry:
    user = await make_user(db)
    diary = await make_diary(db, user)
    entry = await make_entry(
        db, diary, entry_date=date(2026, 5, 19), title=title, body_markdown=body
    )
    entry.body_source = body_source
    entry.flagged_tokens = flagged
    await db.commit()
    await make_event(db, entry=entry, payload=_PICNIC)
    return entry


def _system_prompt(provider: MagicMock) -> str:
    return provider.generate.call_args.args[0]


async def _setup(client: AsyncClient, email: str) -> tuple[dict, dict]:
    r = await client.post(
        "/v1/auth/register", json={"ai_agreement": True, "email": email, "password": "Password1!"}
    )
    auth = {"Authorization": f"Bearer {r.json()['access_token']}"}
    diary = (
        await client.post("/v1/diaries", json={"name": "Diary", "timezone": "UTC"}, headers=auth)
    ).json()
    return auth, diary


async def _create_entry(client: AsyncClient, diary_id: str, auth: dict, **fields) -> dict:
    r = await client.post(
        f"/v1/diaries/{diary_id}/entries",
        json={"entry_date": "2026-05-19", **fields},
        headers=auth,
    )
    assert r.status_code == 201, r.text
    return r.json()


async def _set_columns(db: AsyncSession, entry_id: str, **values) -> None:
    await db.execute(update(Entry).where(Entry.id == uuid.UUID(entry_id)).values(**values))
    await db.commit()


class TestSuggestionOnTheEntry:
    async def test_a_new_entry_has_no_suggestion(self, client):
        auth, diary = await _setup(client, "sg-none@example.com")
        entry = await _create_entry(client, diary["id"], auth)

        r = await client.get(f"/v1/entries/{entry['id']}", headers=auth)

        assert r.json()["suggestion"] is None

    async def test_a_stored_suggestion_is_returned(self, client, db_session):
        auth, diary = await _setup(client, "sg-some@example.com")
        entry = await _create_entry(client, diary["id"], auth, body_markdown="Mine.")
        at = datetime(2026, 11, 12, 9, 30, tzinfo=UTC)
        await _set_columns(
            db_session,
            entry["id"],
            suggested_title="Park day",
            suggested_body_markdown="We went to the park.",
            suggested_flagged_tokens=["Park"],
            suggested_body_source="llm_hybrid",
            suggested_at=at,
        )

        r = await client.get(f"/v1/entries/{entry['id']}", headers=auth)

        assert r.json()["body_markdown"] == "Mine."
        assert r.json()["suggestion"] == {
            "title": "Park day",
            "body_markdown": "We went to the park.",
            "flagged_tokens": ["Park"],
            "body_source": "llm_hybrid",
            "created_at": "2026-11-12T09:30:00Z",
        }

    async def test_missing_flagged_words_read_as_an_empty_list(self, client, db_session):
        auth, diary = await _setup(client, "sg-noflags@example.com")
        entry = await _create_entry(client, diary["id"], auth, body_markdown="Mine.")
        await _set_columns(
            db_session,
            entry["id"],
            suggested_body_markdown="Ours.",
            suggested_body_source="llm",
            suggested_at=datetime(2026, 11, 12, tzinfo=UTC),
        )

        r = await client.get(f"/v1/entries/{entry['id']}", headers=auth)

        assert r.json()["suggestion"]["flagged_tokens"] == []
        assert r.json()["suggestion"]["title"] is None


class TestRegenerateSuggests:
    async def test_an_untouched_ai_draft_gets_a_fresh_draft_as_a_suggestion(
        self, db_session, db_url
    ):
        entry = await _entry_with_picnic(
            db_session, body="We had a picnic.", flagged=["Sandwiches"]
        )
        provider = _provider(_reply("A sunny picnic in the park."))

        await _run_draft(db_url, entry.id, provider, trigger="regenerate")

        after = await _reload(db_session, entry.id)
        assert _system_prompt(provider) == worker_llm.SYSTEM_PROMPT_EVENTS
        assert (after.title, after.body_markdown, after.body_source, after.flagged_tokens) == (
            "Picnic", "We had a picnic.", "llm", ["Sandwiches"]
        )
        assert after.suggested_title == "Picnic day"
        assert after.suggested_body_markdown == "A sunny picnic in the park."
        assert after.suggested_body_source == "llm"
        assert after.suggested_flagged_tokens == []
        assert after.suggested_at is not None

    async def test_the_parents_text_gets_a_blend_as_a_suggestion(self, db_session, db_url):
        entry = await _entry_with_picnic(
            db_session, body="She loved it.", body_source="user", title="Visit from Grandma"
        )
        provider = _provider(_reply("Grandma came to the picnic in the park."))

        await _run_draft(db_url, entry.id, provider, trigger="regenerate")

        after = await _reload(db_session, entry.id)
        assert _system_prompt(provider) == worker_llm.SYSTEM_PROMPT_HYBRID
        assert (after.title, after.body_markdown, after.body_source) == (
            "Visit from Grandma", "She loved it.", "user"
        )
        assert after.suggested_body_source == "llm_hybrid"
        # "Grandma" is only in the parent's title, which counts as a source.
        assert after.suggested_flagged_tokens == []

    async def test_a_flagged_word_stays_flagged_after_regenerate(self, db_session, db_url):
        entry = await _entry_with_picnic(
            db_session, body="We went to Disneyland.", flagged=["Disneyland"]
        )
        provider = _provider(_reply("We had a picnic, then Disneyland."))

        await _run_draft(db_url, entry.id, provider, trigger="regenerate")

        after = await _reload(db_session, entry.id)
        assert after.flagged_tokens == ["Disneyland"]
        assert after.suggested_flagged_tokens == ["Disneyland"]

    async def test_a_new_suggestion_replaces_the_pending_one(self, db_session, db_url):
        entry = await _entry_with_picnic(db_session, body="We had a picnic.")
        await _run_draft(db_url, entry.id, _provider(_reply("First take.")), trigger="regenerate")

        await _run_draft(db_url, entry.id, _provider(_reply("Second take.")), trigger="regenerate")

        after = await _reload(db_session, entry.id)
        assert after.suggested_body_markdown == "Second take."

    async def test_a_failed_regenerate_keeps_the_pending_suggestion(self, db_session, db_url):
        entry = await _entry_with_picnic(db_session, body="We had a picnic.")
        await _run_draft(db_url, entry.id, _provider(_reply("First take.")), trigger="regenerate")

        await _run_draft(db_url, entry.id, _provider(fail=True), trigger="regenerate")

        after = await _reload(db_session, entry.id)
        assert after.body_markdown == "We had a picnic."
        assert after.suggested_body_markdown == "First take."
        last = (
            await db_session.execute(
                select(LLMGeneration)
                .where(LLMGeneration.entry_id == entry.id)
                .order_by(LLMGeneration.created_at.desc())
                .limit(1)
            )
        ).scalar_one()
        assert last.status == "failed"


    async def test_a_reply_with_a_title_but_no_text_is_not_offered(self, db_session, db_url):
        # Accepting it would wipe the parent's text.
        entry = await _entry_with_picnic(db_session, body="Our own words.", body_source="user")

        await _run_draft(
            db_url, entry.id, _provider(_reply("", title="A title only")), trigger="regenerate"
        )

        after = await _reload(db_session, entry.id)
        assert after.body_markdown == "Our own words."
        assert after.suggested_body_markdown is None
        last = (
            await db_session.execute(
                select(LLMGeneration).where(LLMGeneration.entry_id == entry.id)
            )
        ).scalar_one()
        assert last.status == "failed"


class TestWhenTheDraftGoesStraightIn:
    async def test_an_empty_entry_gets_its_first_draft_in_place(self, db_session, db_url):
        entry = await _entry_with_picnic(db_session, body=None, title=None)

        await _run_draft(
            db_url, entry.id, _provider(_reply("A picnic in the park.")), trigger="regenerate"
        )

        after = await _reload(db_session, entry.id)
        assert (after.body_markdown, after.body_source) == ("A picnic in the park.", "llm")
        assert after.suggested_body_markdown is None

    async def test_a_background_redraft_replaces_machine_only_text(self, db_session, db_url):
        entry = await _entry_with_picnic(db_session, body="Old draft.")

        await _run_draft(db_url, entry.id, _provider(_reply("New draft.")))

        after = await _reload(db_session, entry.id)
        assert after.body_markdown == "New draft."
        assert after.suggested_body_markdown is None

    async def test_a_background_redraft_of_the_parents_text_is_a_suggestion(
        self, db_session, db_url
    ):
        entry = await _entry_with_picnic(db_session, body="Our own words.", body_source="user")

        await _run_draft(db_url, entry.id, _provider(_reply("Blended words.")))

        after = await _reload(db_session, entry.id)
        assert after.body_markdown == "Our own words."
        assert after.suggested_body_markdown == "Blended words."

    async def test_text_edited_while_the_ai_works_survives(self, db_session, db_url):
        entry = await _entry_with_picnic(db_session, body=None, title=None)

        async def parent_types_meanwhile():
            await _set_columns(
                db_session, str(entry.id), body_markdown="edited meanwhile", body_source="user"
            )

        await _run_draft(
            db_url,
            entry.id,
            _provider(_reply("A picnic in the park."), before_reply=parent_types_meanwhile),
            trigger="regenerate",
        )

        after = await _reload(db_session, entry.id)
        assert after.body_markdown == "edited meanwhile"
        assert after.suggested_body_markdown == "A picnic in the park."

    async def test_machine_only_text_with_no_events_is_nothing_to_draft_from(
        self, db_session, db_url
    ):
        user = await make_user(db_session)
        diary = await make_diary(db_session, user)
        entry = await make_entry(db_session, diary, body_markdown="An old AI draft.")
        provider = _provider(_reply("Reworded."))

        await _run_draft(db_url, entry.id, provider, trigger="regenerate")

        after = await _reload(db_session, entry.id)
        assert after.body_markdown == "An old AI draft."
        assert after.suggested_body_markdown is None
        assert provider.generate.call_count == 0
        gen = (
            await db_session.execute(
                select(LLMGeneration).where(LLMGeneration.entry_id == entry.id)
            )
        ).scalar_one()
        assert (gen.status, gen.error) == ("failed", "no_inputs")


class TestCallersSayWhy:
    async def test_the_regenerate_button_queues_a_regenerate(self, client):
        auth, diary = await _setup(client, "sg-queue@example.com")
        entry = await _create_entry(client, diary["id"], auth, body_markdown="Mine.")

        with patch.object(worker_tasks.generate_entry_draft, "delay", new=MagicMock()) as delay:
            r = await client.post(f"/v1/entries/{entry['id']}/regenerate", headers=auth)

        assert r.status_code == 200
        delay.assert_called_once_with(entry["id"], trigger="regenerate", job_id=ANY)

    async def test_regenerate_works_on_a_published_entry(self, client):
        auth, diary = await _setup(client, "sg-pub@example.com")
        entry = await _create_entry(client, diary["id"], auth, body_markdown="Mine.")
        await client.post(f"/v1/entries/{entry['id']}/publish", headers=auth)

        with patch.object(worker_tasks.generate_entry_draft, "delay", new=MagicMock()) as delay:
            r = await client.post(f"/v1/entries/{entry['id']}/regenerate", headers=auth)

        assert r.status_code == 200
        delay.assert_called_once_with(entry["id"], trigger="regenerate", job_id=ANY)

    async def test_a_task_queued_before_this_change_runs_as_a_background_redraft(
        self, db_session, db_url
    ):
        entry = await _entry_with_picnic(db_session, body="Old draft.")

        async with _fake_model(db_url, _provider(_reply("New draft."))):
            await worker_tasks._generate_entry_draft(str(entry.id))

        after = await _reload(db_session, entry.id)
        assert after.body_markdown == "New draft."
        assert after.suggested_body_markdown is None

    async def test_an_unknown_trigger_is_treated_as_background(self, db_session, db_url):
        entry = await _entry_with_picnic(db_session, body="Old draft.")

        async with _fake_model(db_url, _provider(_reply("New draft."))):
            await worker_tasks._generate_entry_draft(str(entry.id), "sideways")

        after = await _reload(db_session, entry.id)
        assert after.body_markdown == "New draft."

    async def test_a_regenerate_task_suggests_instead_of_replacing(self, db_session, db_url):
        entry = await _entry_with_picnic(db_session, body="Old draft.")

        async with _fake_model(db_url, _provider(_reply("New draft."))):
            await worker_tasks._generate_entry_draft(str(entry.id), "regenerate")

        after = await _reload(db_session, entry.id)
        assert after.body_markdown == "Old draft."
        assert after.suggested_body_markdown == "New draft."


class TestSpanningRegroup:
    async def test_an_event_joining_an_edited_trip_entry_leaves_the_text_alone(
        self, db_session, db_url
    ):
        user = await make_user(db_session)
        diary = await make_diary(db_session, user, timezone="UTC")
        db_session.add(
            AutoCreationRule(
                diary_id=diary.id,
                name="Trips",
                enabled=True,
                condition={
                    "op": "AND",
                    "children": [
                        {"field": "title", "op": "contains", "value": "Trip",
                         "case_sensitive": False}
                    ],
                },
                options={"recurring": "per_instance", "multi_day": "spanning"},
            )
        )
        await db_session.commit()

        def trip(summary: str) -> dict:
            return {"summary": summary, "start": {"date": "2026-06-01"},
                    "end": {"date": "2026-06-04"}, "attendees": [], "description": "",
                    "location": "", "status": ""}

        first = await make_event(db_session, diary_id=diary.id, payload=trip("Trip flight out"))
        second = await make_event(db_session, diary_id=diary.id, payload=trip("Trip dinner"))

        with patch.object(worker_tasks.generate_entry_draft, "delay", new=MagicMock()):
            await evaluate_event_against_rules(str(first.id), str(diary.id), db_session)
        entry_id = (await db_session.get(Event, first.id)).entry_id
        await _set_columns(
            db_session, str(entry_id), body_markdown="Our trip so far", body_source="user"
        )

        # Joining an existing entry is a redraft, so it goes through the 10-minute
        # coalescing (queue_redraft), not an immediate .delay.
        with (
            patch.object(worker_tasks.generate_entry_draft, "delay", new=MagicMock()) as delay,
            patch.object(worker_tasks, "queue_redraft", new=AsyncMock()) as redraft,
        ):
            await evaluate_event_against_rules(str(second.id), str(diary.id), db_session)
        delay.assert_not_called()
        redraft.assert_awaited_once_with(entry_id)
        async with _fake_model(
            db_url, _provider(_reply("Our trip: a flight out, then dinner.", facts=[1, 2]))
        ):
            # What the delayed task runs once the window closes.
            await worker_tasks._generate_entry_draft(str(entry_id), coalesced=True)

        after = await _reload(db_session, entry_id)
        assert after.body_markdown == "Our trip so far"
        assert after.suggested_body_markdown == "Our trip: a flight out, then dinner."
        assert after.suggested_body_source == "llm_hybrid"


_PENDING = {
    "suggested_title": "Picnic day",
    "suggested_body_markdown": "A sunny picnic with Sam at the Zoo.",
    "suggested_flagged_tokens": ["Zoo"],
    "suggested_body_source": "llm",
    "suggested_at": datetime(2026, 11, 12, 9, 0, tzinfo=UTC),
}


async def _entry_with_suggestion(
    client: AsyncClient, db: AsyncSession, email: str, **overrides
) -> tuple[dict, dict]:
    """An entry with text "We went to Disneyland." (flagged) and a pending suggestion."""
    auth, diary = await _setup(client, email)
    entry = await _create_entry(
        client, diary["id"], auth, title="Old title", body_markdown="We went to Disneyland."
    )
    columns = {**_PENDING, "flagged_tokens": ["Disneyland"], "body_source": "llm", **overrides}
    await _set_columns(db, entry["id"], **columns)
    return auth, entry


class TestAccept:
    async def test_accept_replaces_the_title_and_text(self, client, db_session):
        auth, entry = await _entry_with_suggestion(client, db_session, "acc1@example.com")

        r = await client.post(f"/v1/entries/{entry['id']}/suggestion/accept", headers=auth)

        assert r.status_code == 200
        body = r.json()
        assert body["title"] == "Picnic day"
        assert body["body_markdown"] == "A sunny picnic with Sam at the Zoo."
        assert body["body_source"] == "llm"
        assert body["flagged_tokens"] == ["Zoo"]
        assert body["suggestion"] is None

    async def test_accepting_a_blend_marks_the_text_as_a_blend(self, client, db_session):
        auth, entry = await _entry_with_suggestion(
            client, db_session, "acc2@example.com", suggested_body_source="llm_hybrid"
        )

        r = await client.post(f"/v1/entries/{entry['id']}/suggestion/accept", headers=auth)

        assert r.json()["body_source"] == "llm_hybrid"

    async def test_a_suggestion_without_a_title_keeps_the_existing_one(self, client, db_session):
        auth, entry = await _entry_with_suggestion(
            client, db_session, "acc3@example.com", suggested_title=None
        )

        r = await client.post(f"/v1/entries/{entry['id']}/suggestion/accept", headers=auth)

        assert r.json()["title"] == "Old title"

    async def test_an_old_warning_still_in_the_text_is_kept(self, client, db_session):
        auth, entry = await _entry_with_suggestion(
            client,
            db_session,
            "acc4@example.com",
            suggested_body_markdown="We went to Disneyland, then the Zoo.",
            flagged_tokens=["Disneyland", "Paris"],
        )

        r = await client.post(f"/v1/entries/{entry['id']}/suggestion/accept", headers=auth)

        assert r.json()["flagged_tokens"] == ["Zoo", "Disneyland"]

    async def test_accept_after_the_parent_edited_still_replaces_the_text(
        self, client, db_session
    ):
        auth, entry = await _entry_with_suggestion(
            client, db_session, "acc5@example.com", body_source="user",
            body_markdown="Typed after the suggestion arrived.",
        )

        r = await client.post(f"/v1/entries/{entry['id']}/suggestion/accept", headers=auth)

        assert r.json()["body_markdown"] == "A sunny picnic with Sam at the Zoo."
        assert r.json()["body_source"] == "llm"

    async def test_accept_with_nothing_pending_is_refused(self, client):
        auth, diary = await _setup(client, "acc6@example.com")
        entry = await _create_entry(client, diary["id"], auth, body_markdown="Mine.")

        r = await client.post(f"/v1/entries/{entry['id']}/suggestion/accept", headers=auth)

        assert r.status_code == 409
        assert r.json()["error"]["message"] == "no_suggestion"


class TestDismiss:
    async def test_dismiss_clears_the_suggestion_and_keeps_the_text(self, client, db_session):
        auth, entry = await _entry_with_suggestion(client, db_session, "dis1@example.com")

        r = await client.delete(f"/v1/entries/{entry['id']}/suggestion", headers=auth)

        assert r.status_code == 200
        assert r.json()["suggestion"] is None
        assert r.json()["body_markdown"] == "We went to Disneyland."
        assert r.json()["flagged_tokens"] == ["Disneyland"]
        after = await _reload(db_session, uuid.UUID(entry["id"]))
        assert (after.suggested_body_markdown, after.suggested_title) == (None, None)
        assert (after.suggested_flagged_tokens, after.suggested_body_source) == (None, None)
        assert after.suggested_at is None

    async def test_dismiss_with_nothing_pending_is_refused(self, client):
        auth, diary = await _setup(client, "dis2@example.com")
        entry = await _create_entry(client, diary["id"], auth, body_markdown="Mine.")

        r = await client.delete(f"/v1/entries/{entry['id']}/suggestion", headers=auth)

        assert r.status_code == 409
        assert r.json()["error"]["message"] == "no_suggestion"


class TestViewers:
    async def test_a_viewer_can_neither_accept_nor_dismiss(self, client, db_session):
        auth, entry = await _entry_with_suggestion(client, db_session, "view-owner@example.com")
        r = await client.post(
            "/v1/auth/register",
            json={"ai_agreement": True, "email": "viewer@example.com", "password": "Password1!"},
        )
        viewer_auth = {"Authorization": f"Bearer {r.json()['access_token']}"}
        viewer_id = (await client.get("/v1/auth/me", headers=viewer_auth)).json()["id"]
        db_session.add(
            DiaryPermission(
                diary_id=uuid.UUID(entry["diary_id"]), user_id=uuid.UUID(viewer_id), role="viewer"
            )
        )
        await db_session.commit()

        accept = await client.post(
            f"/v1/entries/{entry['id']}/suggestion/accept", headers=viewer_auth
        )
        dismiss = await client.delete(f"/v1/entries/{entry['id']}/suggestion", headers=viewer_auth)

        # 404: a viewer isn't told that the draft exists.
        assert (accept.status_code, dismiss.status_code) == (404, 404)
        after = await _reload(db_session, uuid.UUID(entry["id"]))
        assert after.suggested_body_markdown is not None


class TestPublishAndEdits:
    async def test_publish_clears_the_suggestion_and_the_warnings(self, client, db_session):
        auth, entry = await _entry_with_suggestion(client, db_session, "pub1@example.com")

        r = await client.post(f"/v1/entries/{entry['id']}/publish", headers=auth)

        assert r.json()["suggestion"] is None
        assert r.json()["flagged_tokens"] == []

    async def test_removing_a_flagged_word_removes_its_warning(self, client, db_session):
        auth, entry = await _entry_with_suggestion(client, db_session, "edit1@example.com")

        r = await client.patch(
            f"/v1/entries/{entry['id']}",
            json={"body_markdown": "We went to the park."},
            headers=auth,
        )

        assert r.json()["flagged_tokens"] == []
        assert r.json()["suggestion"] is not None

    async def test_a_word_left_in_the_title_keeps_its_warning(self, client, db_session):
        auth, entry = await _entry_with_suggestion(client, db_session, "edit2@example.com")

        r = await client.patch(
            f"/v1/entries/{entry['id']}",
            json={"title": "Disneyland!", "body_markdown": "We went to the park."},
            headers=auth,
        )

        assert r.json()["flagged_tokens"] == ["Disneyland"]

    async def test_changing_only_the_date_leaves_the_warnings(self, client, db_session):
        auth, entry = await _entry_with_suggestion(
            client, db_session, "edit3@example.com", flagged_tokens=["Paris"]
        )

        r = await client.patch(
            f"/v1/entries/{entry['id']}", json={"entry_date": "2026-05-20"}, headers=auth
        )

        assert r.json()["flagged_tokens"] == ["Paris"]


class TestPublishedEntries:
    """Regenerate on a published entry (Andrew, 2026-11-12): Edit works there, so does this."""

    async def _published(self, db: AsyncSession, status: str = "published", **kw) -> Entry:
        entry = await _entry_with_picnic(db, **kw)
        entry.status = status
        entry.published_at = datetime.now(UTC)
        await db.commit()
        return entry

    @pytest.mark.parametrize("status", ["published", "just_us"])
    async def test_regenerate_suggests_and_leaves_the_published_text(
        self, db_session, db_url, status
    ):
        entry = await self._published(db_session, status, body="Our day.", body_source="user")

        await _run_draft(db_url, entry.id, _provider(_reply("A new take.")), trigger="regenerate")

        after = await _reload(db_session, entry.id)
        assert (after.status, after.body_markdown) == (status, "Our day.")
        assert after.suggested_body_markdown == "A new take."

    async def test_an_empty_published_entry_still_gets_a_suggestion_not_new_text(
        self, db_session, db_url
    ):
        entry = await self._published(db_session, body=None, title=None)

        await _run_draft(db_url, entry.id, _provider(_reply("A new take.")), trigger="regenerate")

        after = await _reload(db_session, entry.id)
        assert after.body_markdown is None
        assert after.suggested_body_markdown == "A new take."

    @pytest.mark.parametrize("status", ["published", "just_us"])
    async def test_a_background_redraft_never_touches_a_published_entry(
        self, db_session, db_url, status
    ):
        entry = await self._published(db_session, status, body="Our day.")
        provider = _provider(_reply("A new take."))

        await _run_draft(db_url, entry.id, provider)

        after = await _reload(db_session, entry.id)
        assert after.body_markdown == "Our day."
        assert after.suggested_body_markdown is None
        assert provider.generate.call_count == 0

    @pytest.mark.parametrize("status", ["published", "just_us"])
    async def test_a_draft_published_while_the_ai_works_still_gets_its_suggestion(
        self, db_session, db_url, status
    ):
        entry = await _entry_with_picnic(db_session, body="Our day.", body_source="user")

        async def parent_publishes_meanwhile():
            await _set_columns(db_session, str(entry.id), status=status,
                               published_at=datetime.now(UTC))

        await _run_draft(
            db_url, entry.id,
            _provider(_reply("A new take."), before_reply=parent_publishes_meanwhile),
            trigger="regenerate",
        )

        after = await _reload(db_session, entry.id)
        assert (after.status, after.body_markdown) == (status, "Our day.")
        assert after.suggested_body_markdown == "A new take."

    async def test_accepting_on_a_published_entry_adds_no_warnings(self, client, db_session):
        auth, entry = await _entry_with_suggestion(
            client, db_session, "pubacc@example.com", status="published",
            published_at=datetime.now(UTC), flagged_tokens=[],
        )

        r = await client.post(f"/v1/entries/{entry['id']}/suggestion/accept", headers=auth)

        assert r.json()["status"] == "published"
        assert r.json()["body_markdown"] == "A sunny picnic with Sam at the Zoo."
        assert r.json()["flagged_tokens"] == []

    async def test_a_viewer_never_sees_a_pending_suggestion(self, client, db_session):
        auth, entry = await _entry_with_suggestion(
            client, db_session, "pubview-owner@example.com", status="published",
            published_at=datetime.now(UTC),
        )
        r = await client.post(
            "/v1/auth/register",
            json={"ai_agreement": True, "email": "pubview@example.com", "password": "Password1!"},
        )
        viewer_auth = {"Authorization": f"Bearer {r.json()['access_token']}"}
        viewer_id = (await client.get("/v1/auth/me", headers=viewer_auth)).json()["id"]
        db_session.add(
            DiaryPermission(
                diary_id=uuid.UUID(entry["diary_id"]), user_id=uuid.UUID(viewer_id), role="viewer"
            )
        )
        await db_session.commit()

        one = await client.get(f"/v1/entries/{entry['id']}", headers=viewer_auth)
        listed = await client.get(f"/v1/diaries/{entry['diary_id']}/entries", headers=viewer_auth)
        owners = await client.get(f"/v1/entries/{entry['id']}", headers=auth)

        assert one.status_code == 200
        assert "suggestion" not in one.json()
        assert ["suggestion" in e for e in listed.json()] == [False]
        assert owners.json()["suggestion"] is not None


async def test_text_finished_while_publishing_never_lands_on_the_published_entry(
    client: AsyncClient, db_session: AsyncSession, db_url: str
):
    """The publish isn't committed yet when the AI's text is ready: the worker waits for it."""
    entry = await _entry_with_picnic(db_session, body="Read by the parent.", body_source="llm")

    async def publish_uncommitted() -> None:
        await db_session.execute(
            update(Entry).where(Entry.id == entry.id).values(status="published")
        )

    provider = _provider(_reply("Nobody read this."), before_reply=publish_uncommitted)
    draft = asyncio.create_task(_run_draft(db_url, entry.id, provider))
    engine = create_async_engine(db_url)
    try:
        async with engine.connect() as watcher, asyncio.timeout(10):
            while not draft.done():
                waiting = await watcher.scalar(
                    text(
                        "SELECT count(*) FROM pg_stat_activity"
                        " WHERE datname = current_database() AND wait_event_type = 'Lock'"
                    )
                )
                await watcher.rollback()  # pg_stat_activity is fixed for a transaction
                if waiting:
                    break
                await asyncio.sleep(0.02)
    finally:
        await engine.dispose()
    await db_session.commit()
    await draft

    provider.generate.assert_awaited_once()
    after = await _reload(db_session, entry.id)
    assert (after.status, after.body_markdown) == ("published", "Read by the parent.")
