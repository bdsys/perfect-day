"""An event marked private in Google makes no draft by itself, and can be picked by hand."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select, update

import app.workers.tasks as tasks
from app.models import BackfillRun, Diary, DiaryCalendarFilter, Entry, Event, ScanJob
from tests.integration.test_choose_calendars import (  # noqa: F401 (fixtures)
    FAMILY,
    MAIN,
    drafts,
    event,
    google_list,
    mine,
    queued_scan,
)
from tests.integration.test_name_rule import name_condition
from tests.integration.test_name_rule_limit import SCANNED, _add_rule
from tests.integration.test_suggestions import _provider, _reply, _run_draft

SWIM = "Emma swims"


def private(day: float, visibility: str = "private", **extra) -> dict:
    return {**event(day, **extra), "visibility": visibility}


async def _picker(setup) -> list[tuple[str, bool]]:
    r = await setup.client.get(f"/v1/diaries/{setup.id}/calendar-events", headers=setup.headers)
    assert r.status_code == 200, r.text
    return [(e["summary"], e["private"]) for e in r.json()]


async def _pick(setup, external_id: str) -> dict:
    event_id = await setup.db.scalar(
        select(Event.id).where(Event.diary_id == setup.id, Event.external_id == external_id)
    )
    r = await setup.client.post(
        f"/v1/diaries/{setup.id}/entries/from-event",
        json={"event_id": str(event_id)},
        headers=setup.headers,
    )
    assert r.status_code == 201, r.text
    return r.json()


async def _two_calendars(setup) -> None:
    await setup.choose(MAIN, FAMILY)
    await setup.db.execute(update(DiaryCalendarFilter).values(choose_past=False))
    await setup.db.commit()


class TestNoDraftByItself:
    @pytest.mark.parametrize("visibility", ["private", "confidential"])
    async def test_a_scan_leaves_it_to_the_picker(self, mine, visibility):  # noqa: F811
        """The name rule and a rule the owner wrote."""
        diary = await mine.db.get(Diary, mine.id)
        await _add_rule(mine.db, diary, name_condition("swims"))
        await mine.name_rule(**SCANNED)
        await mine.scan({MAIN: [private(1, visibility, id_="secret"), event(2)]})
        assert await mine.drafted() == {"day-2"}
        assert await _picker(mine) == [(SWIM, True)]

    @pytest.mark.parametrize("visibility", ["default", "public"])
    async def test_any_other_is_drafted_as_before(self, mine, visibility):  # noqa: F811
        await mine.name_rule(**SCANNED)
        await mine.scan({MAIN: [private(1, visibility)]})
        assert await mine.drafted() == {"day-1"}

    async def test_one_the_owner_declined_is_still_drafted(self, mine):  # noqa: F811
        """The other parent may have gone (Andrew)."""
        await mine.name_rule(**SCANNED)
        declined = {
            **event(1),
            "attendees": [{"self": True, "email": "s@example.com", "responseStatus": "declined"}],
        }
        await mine.scan({MAIN: [declined]})
        assert await mine.drafted() == {"day-1"}

    async def test_it_takes_none_of_the_first_five(self, mine):  # noqa: F811
        await mine.name_rule()
        await mine.scan({MAIN: [private(1), private(2), *[event(day) for day in range(3, 10)]]})
        assert await mine.drafted() == {f"day-{day}" for day in range(3, 8)}

    async def test_private_in_one_calendar_is_private_in_both(self, mine):  # noqa: F811
        await mine.name_rule(**SCANNED)
        await _two_calendars(mine)
        swim = event(1, id_="swim")
        await mine.scan({MAIN: [swim], FAMILY: [{**swim, "visibility": "private"}]})
        assert await mine.drafted() == set()
        assert await _picker(mine) == [(SWIM, True)]

    async def test_a_backfill_and_a_rule_applied_to_the_past(self, mine):  # noqa: F811
        await mine.name_rule(**SCANNED)
        diary = await mine.db.get(Diary, mine.id)
        rule = await _add_rule(mine.db, diary, name_condition("swims"))
        run = BackfillRun(
            diary_id=mine.id,
            from_date=date(2026, 5, 4),
            to_date=date(2026, 5, 10),
            sources=["google_calendar"],
            status="pending",
        )
        mine.db.add(run)
        await mine.db.commit()
        may = {
            **private(1),
            "start": {"dateTime": "2026-05-05T10:00:00Z"},
            "end": {"dateTime": "2026-05-05T11:00:00Z"},
        }
        with patch("app.workers.backfill._fetch_events_range", AsyncMock(return_value=[may])):
            await tasks._backfill_diary(str(run.id))
        await tasks._apply_rule_backfill(str(rule.id), 365)
        await mine.db.refresh(run)
        assert (run.status, run.events_ingested, run.entries_created) == ("completed", 1, 0)
        assert await mine.entries() == []

    async def test_the_preview_does_not_count_it(self, mine):  # noqa: F811
        await mine.scan({MAIN: [private(1), event(2)]})
        r = await mine.client.post(
            f"/v1/diaries/{mine.id}/rules/preview",
            json={"condition": name_condition("Emma")},
            headers=mine.headers,
        )
        assert r.json()["matched_count"] == 1


class TestPickedByHand:
    async def test_makes_an_entry_the_ai_writes(self, mine, drafts, db_url):  # noqa: F811
        await mine.name_rule(**SCANNED)
        await mine.scan({MAIN: [private(1)]})
        entry = await _pick(mine, "day-1")
        assert drafts.delay.call_count == 1
        provider = _provider(_reply(f"{SWIM}.", title=SWIM))
        await _run_draft(db_url, uuid.UUID(entry["id"]), provider)
        assert SWIM in str(provider.generate.call_args)
        assert await _picker(mine) == []

    async def test_always_add_is_not_offered(self, mine):  # noqa: F811
        """That rule would never take it."""
        await mine.scan({MAIN: [private(1), event(2, title="Dentist")]})
        for picked, title in (("day-1", None), ("day-2", "Dentist")):
            entry = await _pick(mine, picked)
            r = await mine.client.get(
                f"/v1/entries/{entry['id']}/always-rule", headers=mine.headers
            )
            assert r.json()["title"] == title

    async def test_one_google_hides_is_not_listed(self, mine):  # noqa: F811
        """Someone else's private event has no title and no details."""
        hidden = private(1)
        del hidden["summary"]
        await mine.scan({MAIN: [hidden, private(2, title="Clinic")]})
        assert await _picker(mine) == [("Clinic", True)]


class TestMarkedLater:
    async def test_the_draft_stays_as_it_is(self, mine, db_url):  # noqa: F811
        await mine.name_rule(**SCANNED)
        swim = event(1)
        await mine.scan({MAIN: [swim]})
        [entry] = await mine.entries()
        await _run_draft(db_url, entry.id, _provider(_reply(f"{SWIM}.", title=SWIM)))
        [entry] = await mine.entries()
        before = entry.body_markdown
        assert before

        # Edited in the same go, which would redraft any other event's entry.
        with patch("app.workers.tasks.queue_redraft", AsyncMock()) as redraft:
            await mine.scan({MAIN: [{**swim, "visibility": "private", "location": "Clinic"}]})
        redraft.assert_not_called()

        # Nor does any other automatic redraft send it.
        provider = _provider(_reply("Something else."))
        await _run_draft(db_url, entry.id, provider)
        provider.generate.assert_not_called()
        [entry] = await mine.entries()
        assert (entry.body_markdown, entry.deleted_at) == (before, None)

        # A person asking for a new version of this entry has chosen it.
        await _run_draft(db_url, entry.id, provider, trigger="regenerate")
        provider.generate.assert_called()

    async def test_marked_in_one_calendar_neither_copy_is_sent(self, mine, db_url):  # noqa: F811
        await mine.name_rule(**SCANNED)
        await _two_calendars(mine)
        swim = event(1)
        await mine.scan({MAIN: [swim], FAMILY: [swim]})
        [entry] = await mine.entries()
        await mine.scan({MAIN: [], FAMILY: [{**swim, "visibility": "private"}]})
        provider = _provider(_reply("Something else."))
        await _run_draft(db_url, entry.id, provider)
        provider.generate.assert_not_called()

    async def test_before_its_first_draft_it_gets_the_plain_list(
        self, mine, db_url  # noqa: F811
    ):
        await mine.name_rule(**SCANNED)
        swim = event(1)
        await mine.scan({MAIN: [swim]})
        await mine.scan({MAIN: [{**swim, "visibility": "private"}]})
        [entry] = await mine.entries()
        provider = _provider(_reply("Something else."))
        await _run_draft(db_url, entry.id, provider)
        provider.generate.assert_not_called()
        [entry] = await mine.entries()
        assert entry.body_source == "fallback" and SWIM in entry.body_markdown

    async def test_no_longer_private_is_like_any_other(self, mine):  # noqa: F811
        await mine.name_rule(**SCANNED)
        swim = event(1)
        await mine.scan({MAIN: [{**swim, "visibility": "private"}]})
        assert await mine.drafted() == set()
        await mine.scan({MAIN: [swim]})
        assert await mine.drafted() == {"day-1"}

    async def test_stored_before_the_flag_was_kept(self, mine):  # noqa: F811
        """The first read after the upgrade is a full one and brings the flag."""
        swim = event(1)
        await mine.scan({MAIN: [swim]})
        stored = (await mine.db.execute(select(Event))).scalar_one()
        stored.payload = {k: v for k, v in stored.payload.items() if k != "visibility"}
        await mine.db.commit()
        assert await _picker(mine) == [(SWIM, False)]
        await mine.scan({MAIN: [{**swim, "visibility": "private"}]})
        assert await _picker(mine) == [(SWIM, True)]


async def test_its_title_is_no_example_for_rule_suggestions(mine):  # noqa: F811
    from app.services.rule_suggestions import load_input

    await mine.scan({MAIN: [private(1, title="Clinic"), event(2, title="Zoo")]})
    for picked in ("day-1", "day-2"):
        await _pick(mine, picked)
    await mine.db.execute(update(Entry).values(status="published"))
    await mine.db.commit()
    found = await load_input(mine.db, mine.id, datetime.now(tz=UTC), "UTC")
    assert [pair["summary"] for pair in found.sent] == ["Zoo"]


async def test_one_deleted_while_there_was_no_token(mine):  # noqa: F811
    """A full read asks for deleted events too, or it would stay stored for ever."""
    swim = event(1)
    await mine.scan({MAIN: [swim]})
    await mine.scan({MAIN: [{**swim, "status": "cancelled"}]})
    assert await _picker(mine) == []


async def test_the_main_calendar_carries_on_after_the_tokens_were_cleared(mine):  # noqa: F811
    """Migration 0058 clears them. Another calendar ticked before the next scan must not make
    the main one look new, with a second choice among its past events."""
    await mine.scan({MAIN: [event(1)]})
    await mine.db.execute(
        update(ScanJob).where(ScanJob.diary_id == mine.id).values(last_calendar_cursor=None)
    )
    await mine.db.commit()
    await mine.choose(MAIN, FAMILY)
    rows = await mine.rows()
    assert (rows[MAIN].choose_past, rows[FAMILY].choose_past) == (False, True)
    assert rows[MAIN].last_read_at is not None
