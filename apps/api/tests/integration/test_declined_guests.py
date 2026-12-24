"""Someone who said no to a calendar invitation never reaches the AI as a guest.

Vision test 4, "True": a draft must not say a person was there who declined. The
events here come in as Google sends them and go through the real ingest and drafting
code; only the model is a stand-in, and the tests read what it was sent. Every way a
draft starts (rule, calendar pick, backfill, redraft on edit, Regenerate) goes through
``generate_draft_for_entry``.
"""

from __future__ import annotations

import uuid
from datetime import date
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import select, update

from app.models import Entry, Event
from tests.fixtures.factories import make_diary, make_entry, make_user
from tests.integration.test_suggestions import _provider, _reload, _reply, _run_draft

GRANDMA = {"displayName": "Grandma", "email": "g@example.com", "responseStatus": "needsAction"}
UNCLE_NO = {"displayName": "Rupert", "email": "r@example.com", "responseStatus": "declined"}
NAMELESS_NO = {"email": "n@example.com", "responseStatus": "declined"}
OWNER = {"email": "owner@example.com", "self": True, "organizer": True}


def _google(external_id: str, summary: str, hour: int, attendees: list[dict]) -> dict:
    return {
        "id": external_id,
        "summary": summary,
        "status": "confirmed",
        "start": {"dateTime": f"2026-05-19T{hour:02}:00:00Z"},
        "end": {"dateTime": f"2026-05-19T{hour + 1:02}:00:00Z"},
        "attendees": attendees,
    }


async def _entry(db, *google_events: dict, body: str | None = None, source: str = "llm") -> Entry:
    """An entry holding *google_events*, each stored by the scan's own ingest."""
    from app.workers.tasks import _ingest_calendar_event

    diary = await make_diary(db, await make_user(db), timezone="UTC")
    entry = await make_entry(
        db, diary, entry_date=date(2026, 5, 19), title="Picnic", body_markdown=body
    )
    entry.body_source = source
    await db.commit()
    with patch("app.workers.tasks.evaluate_rules_for_event"):
        for data in google_events:
            event_id = await _ingest_calendar_event(data, diary.id, "UTC")
            await db.execute(
                update(Event).where(Event.id == uuid.UUID(str(event_id))).values(entry_id=entry.id)
            )
    await db.commit()
    return entry


def _sent(provider: MagicMock) -> str:
    _, diary_context, entry_data = provider.generate.call_args.args
    return diary_context + "\n" + entry_data


PICNIC = _google("evt-1", "Picnic", 12, [GRANDMA, UNCLE_NO, NAMELESS_NO])


@pytest.mark.parametrize(
    ("body", "source", "trigger"),
    [
        (None, "llm", "background"),  # first draft: rule, pick, backfill
        ("Grandma and Rupert came.", "llm", "background"),  # redraft on edit
        ("Grandma and Rupert came.", "llm", "regenerate"),
        ("A sunny lunch.", "user", "regenerate"),  # blended with the parent's words
        ("A sunny lunch.", "user", "background"),
    ],
)
async def test_a_no_never_reaches_the_ai(client, db_session, db_url, body, source, trigger):
    entry = await _entry(db_session, PICNIC, body=body, source=source)
    provider = _provider(_reply("Grandma was invited to a picnic."))

    await _run_draft(db_url, entry.id, provider, trigger=trigger)

    assert 'invited: "Grandma"' in _sent(provider)
    assert "Rupert" not in _sent(provider)


async def test_a_draft_that_names_them_anyway_is_flagged(client, db_session, db_url):
    entry = await _entry(db_session, PICNIC)
    provider = _provider(_reply("A picnic with Rupert."))

    await _run_draft(db_url, entry.id, provider)

    assert (await _reload(db_session, entry.id)).flagged_tokens == ["Rupert"]


async def test_each_event_of_an_entry_keeps_its_own_answers(client, db_session, db_url):
    said_yes = {**UNCLE_NO, "responseStatus": "accepted"}
    entry = await _entry(db_session, PICNIC, _google("evt-2", "Swim", 15, [said_yes]))
    # The reply cites only the picnic, which Rupert said no to.
    provider = _provider(_reply("A picnic. Rupert was invited.", facts=[1]))

    await _run_draft(db_url, entry.id, provider)

    picnic, swim = [line for line in _sent(provider).splitlines() if "<event " in line]
    assert "Rupert" not in picnic
    assert 'invited: "Rupert"' in swim
    assert (await _reload(db_session, entry.id)).flagged_tokens == ["Rupert"]


async def test_the_owners_own_no_leaves_them_out_and_still_drafts(client, db_session, db_url):
    # Decided 2026-12-22: an event the owner declined still makes a draft.
    owner_no = {**OWNER, "responseStatus": "declined"}
    entry = await _entry(db_session, _google("evt-1", "Picnic", 12, [GRANDMA, owner_no]))
    provider = _provider(_reply("Grandma was invited to a picnic."))

    await _run_draft(db_url, entry.id, provider)

    assert 'invited: "Grandma"' in _sent(provider)


async def test_a_late_no_counts_at_the_next_draft(client, db_session, db_url):
    from app.workers.tasks import _ingest_calendar_event

    coming = {**UNCLE_NO, "responseStatus": "accepted"}
    entry = await _entry(db_session, _google("evt-1", "Picnic", 12, [GRANDMA, coming]))
    first = _provider(_reply("Grandma and Rupert were invited to a picnic."))
    await _run_draft(db_url, entry.id, first)
    assert 'invited: "Grandma, Rupert"' in _sent(first)

    diary_id = (
        await db_session.execute(select(Entry.diary_id).where(Entry.id == entry.id))
    ).scalar_one()
    late_no = _google("evt-1", "Picnic", 12, [GRANDMA, UNCLE_NO])
    await _ingest_calendar_event(late_no, diary_id, "UTC")
    # Nothing rewrites the draft by itself.
    assert "Rupert" in (await _reload(db_session, entry.id)).body_markdown

    second = _provider(_reply("Grandma was invited to a picnic."))
    await _run_draft(db_url, entry.id, second, trigger="regenerate")
    assert "Rupert" not in _sent(second)
