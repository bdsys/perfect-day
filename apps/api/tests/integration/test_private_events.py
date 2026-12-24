"""An event marked private in Google makes no draft by itself, and can be picked by hand."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select, update

import app.workers.tasks as tasks
from app.models import (
    AutoCreationRule,
    BackfillRun,
    Diary,
    DiaryCalendarFilter,
    Entry,
    Event,
    LLMGeneration,
    OAuthToken,
    ScanJob,
)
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
from tests.integration.test_name_rule_limit import SCANNED, _add_rule, _ago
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


async def _forget(setup, *ids: str) -> None:
    """As the release before stored them: no mark, whatever Google said."""
    stored = await setup.db.execute(
        select(Event)
        .where(Event.diary_id == setup.id, Event.external_id.in_(ids))
        .execution_options(populate_existing=True)
    )
    for one in stored.scalars():
        one.payload = {k: v for k, v in one.payload.items() if k != "visibility"}
    await setup.db.commit()


async def _connection(setup, *, lost: bool) -> None:
    await setup.db.execute(
        update(OAuthToken).values(revoked_at=datetime.now(tz=UTC) if lost else None)
    )
    await setup.db.commit()


async def _marks(setup) -> dict[str, str | None]:
    rows = await setup.db.execute(
        select(Event.external_id, Event.payload["visibility"].astext).where(
            Event.diary_id == setup.id
        )
    )
    return dict(rows.tuples().all())


class TestStoredBeforeTheMarkWasKept:
    """Until its calendar is read again nobody knows if such an event is private."""

    async def _upgraded_while_lost(self, mine) -> tuple[dict, dict]:  # noqa: F811
        """Two events of tomorrow are stored without a mark, the connection is lost, they end."""
        await mine.name_rule(**SCANNED)
        diary = await mine.db.get(Diary, mine.id)
        await _add_rule(mine.db, diary, name_condition("swims"))
        # One that takes everything.
        everything = {"field": "title", "op": "not_contains", "value": "zzz"}
        await _add_rule(mine.db, diary, {"op": "AND", "children": [everything]})
        await mine.scan({MAIN: [event(-1, id_="swim"), event(-2, id_="clinic")]})
        assert await mine.drafted() == set()
        await _forget(mine, "swim", "clinic")
        await _connection(mine, lost=True)
        for external_id, days in (("swim", 1), ("clinic", 2)):
            await mine.db.execute(
                update(Event)
                .where(Event.external_id == external_id)
                .values(occurred_at=_ago(days + 0.04), ends_at=_ago(days))
            )
        await mine.db.commit()
        return event(1, id_="swim"), private(2, id_="clinic")

    async def test_a_lost_connection_makes_no_draft_until_it_is_back(
        self, mine, drafts  # noqa: F811
    ):
        swim, clinic = await self._upgraded_while_lost(mine)
        await mine.scan({})
        assert mine.asked == []
        assert await mine.entries() == []
        drafts.delay.assert_not_called()

        await _connection(mine, lost=False)
        await mine.scan({MAIN: [swim, clinic]})
        assert await mine.drafted() == {"swim"}
        assert drafts.delay.call_count == 1

    async def test_nor_does_a_read_that_fails(self, mine, drafts):  # noqa: F811
        await self._upgraded_while_lost(mine)
        await _connection(mine, lost=False)
        run = await mine.scan({MAIN: RuntimeError("no answer")})
        assert run.status == "partial"
        assert await mine.entries() == []
        drafts.delay.assert_not_called()

    async def test_nor_any_other_way_in(self, mine, drafts):  # noqa: F811
        """A new name, "Apply to past days", the backfill's name rule, the sweep."""
        await self._upgraded_while_lost(mine)
        await mine.db.execute(
            update(AutoCreationRule)
            .where(AutoCreationRule.source == "auto_name")
            .values(past_until=None, past_picks=None)
        )
        await mine.db.commit()
        await tasks.look_back_for_new_name(mine.id)
        for rule_id in (await mine.db.execute(select(AutoCreationRule.id))).scalars().all():
            await tasks._apply_rule_backfill(str(rule_id), 30)
        await tasks.sweep_due_events(mine.id, name_dates=(_ago(30), _ago(0)))
        await mine.db.execute(update(Event).values(rules_evaluated_at=_ago(0.5)))
        await mine.db.commit()
        await tasks.run_name_rule(mine.id, _ago(30), _ago(0))
        for event_id in (await mine.db.execute(select(Event.id))).scalars().all():
            await tasks._evaluate_rules_for_event(str(event_id), str(mine.id))
        assert await mine.entries() == []
        drafts.delay.assert_not_called()
        r = await mine.client.post(
            f"/v1/diaries/{mine.id}/rules/preview",
            json={"condition": name_condition("Emma")},
            headers=mine.headers,
        )
        assert r.json()["matched_count"] == 0

    async def test_it_can_be_picked_by_hand(self, mine, drafts, db_url):  # noqa: F811
        await self._upgraded_while_lost(mine)
        assert await _picker(mine) == [(SWIM, False), (SWIM, False)]
        entry = await _pick(mine, "clinic")
        assert drafts.delay.call_count == 1
        provider = _provider(_reply(f"{SWIM}.", title=SWIM))
        await _run_draft(db_url, uuid.UUID(entry["id"]), provider)
        assert SWIM in str(provider.generate.call_args)

    async def test_an_event_google_sends_without_the_field_is_stored_as_default(
        self, mine  # noqa: F811
    ):
        """Google leaves the field out for its default. Kept as unknown, no ordinary event
        would ever be drafted: here a new one, and one stored before the mark was kept."""
        await mine.name_rule(**SCANNED)
        old, new = event(-1, id_="old"), event(1, id_="new")
        assert "visibility" not in old and "visibility" not in new
        await mine.scan({MAIN: [old]})
        await _forget(mine, "old")
        assert await _marks(mine) == {"old": None}

        await mine.scan({MAIN: [old, new, {**event(-3, id_="null"), "visibility": None}]})
        assert await _marks(mine) == {"old": "default", "new": "default", "null": "default"}
        assert await mine.drafted() == {"new"}
        await mine.scan({MAIN: [event(0.5, id_="old")]})
        assert await mine.drafted() == {"new", "old"}

    async def test_a_copy_in_a_calendar_that_was_not_read(self, mine):  # noqa: F811
        """The other calendar may have it as private: wait for that one."""
        await mine.name_rule(**SCANNED)
        await _two_calendars(mine)
        await mine.scan({MAIN: [event(-1, id_="swim")], FAMILY: [event(-1, id_="swim")]})
        await _forget(mine, "swim")
        swim = event(1, id_="swim")
        starts, ends = (datetime.fromisoformat(swim[k]["dateTime"]) for k in ("start", "end"))
        await mine.db.execute(update(Event).values(occurred_at=starts, ends_at=ends))
        await mine.db.commit()
        await mine.scan({MAIN: [swim], FAMILY: RuntimeError("no answer")})
        assert await mine.drafted() == set()
        await mine.scan({MAIN: [], FAMILY: [swim]})
        assert await mine.drafted() == {"swim"}
        assert len(await mine.entries()) == 1

    async def test_a_draft_waiting_at_the_upgrade(self, mine, db_url):  # noqa: F811
        """It gets the plain list, and the AI's text once Google has told."""
        await mine.name_rule(**SCANNED)
        swim = event(1)
        await mine.scan({MAIN: [swim]})
        [entry] = await mine.entries()
        await _forget(mine, "day-1")
        provider = _provider(_reply(f"{SWIM}.", title=SWIM))
        await _run_draft(db_url, entry.id, provider)
        provider.generate.assert_not_called()
        [entry] = await mine.entries()
        assert entry.body_source == "fallback"
        assert await mine.db.scalar(select(LLMGeneration.id)) is None

        with patch("app.workers.tasks.queue_redraft", AsyncMock()) as redraft:
            await mine.scan({MAIN: [swim]})
        redraft.assert_awaited_once_with(entry.id)
        await _run_draft(db_url, entry.id, provider)
        provider.generate.assert_called_once()

    async def test_a_written_draft_is_left_alone(self, mine, db_url):  # noqa: F811
        """Reading it for the mark is no reason to write it again."""
        await mine.name_rule(**SCANNED)
        swim = event(1)
        await mine.scan({MAIN: [swim]})
        [entry] = await mine.entries()
        provider = _provider(_reply(f"{SWIM}.", title=SWIM))
        await _run_draft(db_url, entry.id, provider)
        [entry] = await mine.entries()
        before = entry.body_markdown
        await _forget(mine, "day-1")
        await _run_draft(db_url, entry.id, provider)
        assert provider.generate.call_count == 1
        with patch("app.workers.tasks.queue_redraft", AsyncMock()) as redraft:
            await mine.scan({MAIN: [swim]})
        redraft.assert_not_called()
        [entry] = await mine.entries()
        assert entry.body_markdown == before


class TestAfterARollbackAndANewUpgrade:
    """The older release stored events without a mark and kept the sync tokens, and migration
    0058 doesn't run again. The next scan notices, with nobody doing anything."""

    async def _over(self, mine, external_id: str, days: float) -> None:  # noqa: F811
        await mine.db.execute(
            update(Event)
            .where(Event.external_id == external_id)
            .values(occurred_at=_ago(days + 0.04), ends_at=_ago(days))
        )
        await mine.db.commit()

    async def test_the_calendar_is_read_whole_once(self, mine):  # noqa: F811
        await mine.name_rule(**SCANNED)
        await mine.scan({MAIN: [event(-1, id_="swim"), event(-2, id_="gone")]})
        await _forget(mine, "swim", "gone")
        await self._over(mine, "swim", 1)
        await self._over(mine, "gone", 2)

        # Deleted in Google meanwhile: "gone" doesn't come, and must not be asked for for ever.
        await mine.scan({MAIN: [event(1, id_="swim")]})
        assert mine.asked == [(MAIN, None)]
        assert await mine.drafted() == {"swim"}
        assert await _marks(mine) == {"swim": "default", "gone": "unknown"}

        await mine.scan({MAIN: []})
        assert mine.asked == [(MAIN, "token of primary")]
        assert await mine.drafted() == {"swim"}
        # Nobody knows if it was private: a person can still pick it.
        assert await _picker(mine) == [(SWIM, False)]

        # Google has it after all.
        await mine.scan({MAIN: [event(2, id_="gone")]})
        assert await mine.drafted() == {"swim", "gone"}

    async def test_only_the_calendar_it_is_in(self, mine):  # noqa: F811
        await _two_calendars(mine)
        await mine.scan({MAIN: [event(1)], FAMILY: [event(2)]})
        await _forget(mine, "day-2")
        await mine.scan({MAIN: [], FAMILY: [event(2)]})
        assert mine.asked == [(MAIN, "token of primary"), (FAMILY, None)]

    async def test_a_private_one_still_makes_no_draft(self, mine):  # noqa: F811
        await mine.name_rule(**SCANNED)
        await mine.scan({MAIN: [event(-1, id_="secret")]})
        await _forget(mine, "secret")
        await self._over(mine, "secret", 1)
        await mine.scan({MAIN: [private(1, id_="secret")]})
        assert await mine.drafted() == set()

    async def test_a_read_that_fails_is_tried_again(self, mine):  # noqa: F811
        await mine.scan({MAIN: [event(1)]})
        await _forget(mine, "day-1")
        await mine.scan({MAIN: RuntimeError("no answer")})
        assert await _marks(mine) == {"day-1": None}
        await mine.scan({MAIN: [event(1)]})
        assert mine.asked == [(MAIN, None)]
        assert await _marks(mine) == {"day-1": "default"}

    async def test_one_that_could_not_be_stored_is_asked_for_again(self, mine):  # noqa: F811
        await mine.scan({MAIN: [event(1)]})
        await _forget(mine, "day-1")
        failing = AsyncMock(side_effect=RuntimeError("no"))
        with (
            patch("app.workers.tasks._ingest_calendar_event", failing),
            patch("app.workers.tasks.ingest_calendar_event.delay"),
        ):
            await mine.scan({MAIN: [event(1)]})
        assert await _marks(mine) == {"day-1": None}

    async def test_what_a_scan_does_not_read_changes_nothing(self, mine):  # noqa: F811
        """An event from before the 90 days, and a scan of a short window."""
        await mine.scan({MAIN: [event(1), event(2)]})
        await _forget(mine, "day-1")
        await self._over(mine, "day-1", 120)
        await mine.scan({MAIN: []})
        assert mine.asked == [(MAIN, "token of primary")]
        await _forget(mine, "day-2")
        await mine.scan({MAIN: []}, past_days=1)
        assert await _marks(mine) == {"day-1": None, "day-2": None}


async def test_a_copy_off_the_entry_keeps_it_from_the_ai(mine, db_url):  # noqa: F811
    """The entry was made first; the calendar with the private copy was ticked later."""
    await mine.name_rule(**SCANNED)
    swim = event(1)
    await mine.scan({MAIN: [swim]})
    [entry] = await mine.entries()
    await _two_calendars(mine)
    await mine.scan({MAIN: [], FAMILY: [{**swim, "id": "copy", "visibility": "private"}]})
    assert await mine.drafted() == {"day-1"}
    provider = _provider(_reply("Something else."))
    await _run_draft(db_url, entry.id, provider)
    provider.generate.assert_not_called()


@pytest.mark.parametrize("copy", ["private", "unread"])
@pytest.mark.parametrize("picked", [True, False])
async def test_a_copy_of_one_is_no_example_either(mine, copy, picked):  # noqa: F811
    """Picked by hand and published, or never on an entry together: the title and place of a
    private meeting don't reach the AI through its copy in another calendar."""
    from app.services.rule_suggestions import load_input

    await _two_calendars(mine)
    clinic = {**event(1, title="Clinic", id_="clinic"), "location": "Elm Street"}
    zoo = event(2, title="Zoo", id_="zoo")
    if picked:
        await mine.scan({MAIN: [clinic, zoo], FAMILY: [{**clinic, "visibility": "private"}]})
        await _pick(mine, "zoo")
        main_copy = await mine.db.scalar(
            select(Event.id).where(Event.external_id == "clinic", Event.calendar_id == MAIN)
        )
        r = await mine.client.post(
            f"/v1/diaries/{mine.id}/entries/from-event",
            json={"event_id": str(main_copy)},
            headers=mine.headers,
        )
        assert r.status_code == 201, r.text
    else:
        await mine.scan({MAIN: [clinic, zoo], FAMILY: []})
        for external_id in ("clinic", "zoo"):
            await _pick(mine, external_id)
        await mine.scan({MAIN: [], FAMILY: [{**clinic, "visibility": "private"}]})
    if copy == "unread":
        family = (
            await mine.db.execute(
                select(Event)
                .where(Event.calendar_id == FAMILY)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        family.payload = {k: v for k, v in family.payload.items() if k != "visibility"}
    await mine.db.execute(update(Entry).values(status="published"))
    await mine.db.commit()
    found = await load_input(mine.db, mine.id, datetime.now(tz=UTC), "UTC")
    assert found.sent == [{"summary": "Zoo", "location": ""}]
