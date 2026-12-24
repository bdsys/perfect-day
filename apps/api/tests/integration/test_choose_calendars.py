"""The owner chooses which Google calendars a diary reads (row 76)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

import app.workers.tasks as tasks
from app.models import (
    AutoCreationRule,
    Diary,
    DiaryCalendarFilter,
    Entry,
    Event,
    OAuthToken,
    ScanJob,
    ScanRun,
    User,
)
from app.services.google_calendars import GoogleCalendar
from app.services.google_photos import GoogleUnavailable
from tests.integration.sharing_helpers import accept, invite, make_shared_diary, register
from tests.integration.test_name_rule import name_condition
from tests.integration.test_name_rule_limit import SCANNED, _add_rule, _ago

FAMILY = "family@group.calendar.google.com"
SCHOOL = "school@group.calendar.google.com"
WORK = "boss@example.com"
MAIN = "primary"

LISTED = [
    GoogleCalendar(MAIN, "sam@example.com", shared=False),
    GoogleCalendar(FAMILY, "Family", shared=False),
    GoogleCalendar(SCHOOL, "School", shared=False),
    GoogleCalendar(WORK, "Boss", shared=True),
]


@pytest.fixture(autouse=True)
def drafts(client):
    """Drafts are recorded, not queued."""
    with patch("app.workers.tasks.generate_entry_draft") as task:
        yield task


@pytest.fixture(autouse=True)
def google_list():
    """What the owner's Google account lists."""
    with (
        patch("app.services.google_calendars.list_calendars", AsyncMock(return_value=LISTED)) as m,
        patch("app.workers.token_refresh.ensure_fresh_access_token", AsyncMock(return_value="t")),
    ):
        yield m


@pytest.fixture(autouse=True)
def queued_scan():
    with patch("app.workers.tasks.scan_diary.delay") as delay:
        yield delay


def http_error(status: int, reason: str = "") -> httpx.HTTPStatusError:
    request = httpx.Request("GET", f"https://www.googleapis.com/calendars/{WORK}/events")
    body = {"error": {"errors": [{"reason": reason}]}}
    return httpx.HTTPStatusError(
        "no", request=request, response=httpx.Response(status, json=body, request=request)
    )


def event(day: float, *, title="Emma swims", id_=None) -> dict:
    """An hour-long event as Google sends it, that ended this many days ago."""
    return {
        "id": id_ or f"day-{day}",
        "summary": title,
        "start": {"dateTime": (_ago(day) - timedelta(hours=1)).isoformat()},
        "end": {"dateTime": _ago(day).isoformat()},
    }


class Setup:
    """An owner signed in with Google connected, and their diary."""

    def __init__(self, client, db: AsyncSession, headers: dict, diary_id: str) -> None:
        self.client, self.db, self.headers = client, db, headers
        self.id = uuid.UUID(diary_id)
        self.asked: list[tuple[str, str | None]] = []

    async def get(self, headers=None):
        return await self.client.get(
            f"/v1/diaries/{self.id}/calendars", headers=headers or self.headers
        )

    async def put(self, *ids: str, headers=None):
        return await self.client.put(
            f"/v1/diaries/{self.id}/calendars",
            json={"calendar_ids": list(ids)},
            headers=headers or self.headers,
        )

    async def choose(self, *ids: str) -> None:
        r = await self.put(*ids)
        assert r.status_code == 200, r.text

    async def picker(self) -> list[str]:
        r = await self.client.get(
            f"/v1/diaries/{self.id}/calendar-events", headers=self.headers
        )
        assert r.status_code == 200, r.text
        return [e["summary"] for e in r.json()]

    async def scan(self, answers: dict[str, list[dict] | Exception], **window) -> ScanRun:
        """One scan. A calendar that is read but not in *answers* fails the test."""
        self.asked = []

        async def fetch(calendar_id, sync_token, *args, **kwargs):
            self.asked.append((calendar_id, sync_token))
            answer = answers[calendar_id]
            if isinstance(answer, Exception):
                raise answer
            return [dict(e) for e in answer], f"token of {calendar_id}"

        await self.db.execute(
            update(ScanJob).where(ScanJob.diary_id == self.id).values(next_scan_after=None)
        )
        await self.db.commit()
        with patch("app.workers.calendar_sync._fetch_events", fetch):
            await tasks._scan_diary(str(self.id), **window)
        return (
            await self.db.execute(
                select(ScanRun)
                .where(ScanRun.diary_id == self.id)
                .order_by(ScanRun.created_at.desc())
                .limit(1)
            )
        ).scalar_one()

    async def drafted(self) -> set[str | None]:
        rows = await self.db.execute(
            select(Event.external_id).where(
                Event.diary_id == self.id, Event.entry_id.is_not(None)
            )
        )
        return set(rows.scalars())

    async def entries(self) -> list[Entry]:
        rows = await self.db.execute(
            select(Entry)
            .where(Entry.diary_id == self.id)
            .execution_options(populate_existing=True)
        )
        return list(rows.scalars())

    async def rows(self) -> dict[str, DiaryCalendarFilter]:
        rows = await self.db.execute(
            select(DiaryCalendarFilter)
            .where(DiaryCalendarFilter.diary_id == self.id)
            .execution_options(populate_existing=True)
        )
        return {row.google_calendar_id: row for row in rows.scalars()}

    async def job(self) -> ScanJob:
        return (
            await self.db.execute(
                select(ScanJob)
                .where(ScanJob.diary_id == self.id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()

    async def name_rule(self, **extra) -> AutoCreationRule:
        diary = await self.db.get(Diary, self.id)
        return await _add_rule(
            self.db, diary, name_condition("Emma"), source="auto_name", **extra
        )


async def _connect(db: AsyncSession, email: str, **extra) -> None:
    user_id = await db.scalar(select(User.id).where(User.email == email))
    db.add(
        OAuthToken(
            user_id=user_id,
            provider="google",
            access_token_ciphertext=b"not-a-real-ciphertext",
            scopes_granted=["calendar.readonly"],
            **extra,
        )
    )
    await db.commit()


@pytest.fixture
async def mine(client, db_session) -> Setup:
    headers, diary_id = await make_shared_diary(client, "cal-owner@example.com", tier="plus")
    await _connect(db_session, "cal-owner@example.com")
    return Setup(client, db_session, headers, diary_id)


class TestTheList:
    async def test_a_diary_nobody_touched_reads_the_main_calendar_only(self, mine):
        body = (await mine.get()).json()
        assert body["calendar"] == "connected"
        assert body["calendars"][0] == {
            "id": MAIN,
            "name": "sam@example.com",
            "main": True,
            "shared": False,
            "selected": True,
            "problem": None,
        }
        assert [c["selected"] for c in body["calendars"]] == [True, False, False, False]
        assert body["calendars"][3]["shared"] is True
        assert await mine.rows() == {}
        await mine.scan({MAIN: []})
        assert mine.asked == [(MAIN, None)]

    async def test_saving_the_same_choice_changes_nothing(self, mine, queued_scan):
        await mine.choose(MAIN)
        assert await mine.rows() == {}
        queued_scan.assert_not_called()

    async def test_only_the_owner(self, client, mine):
        invited = await invite(
            client, mine.headers, str(mine.id), "cal-viewer@example.com", "viewer"
        )
        member = await register(client, "cal-viewer@example.com")
        assert (await accept(client, member, invited["token"])).status_code == 200
        stranger = await register(client, "cal-stranger@example.com")
        for headers, status in ((member, 403), (stranger, 404)):
            assert (await mine.get(headers)).status_code == status
            assert (await mine.put(FAMILY, headers=headers)).status_code == status
        assert await mine.rows() == {}

    async def test_a_calendar_the_account_does_not_have_is_refused(self, mine):
        r = await mine.put(MAIN, "someone@example.com")
        assert (r.status_code, r.json()["error"]["message"]) == (422, "calendar_unknown")
        assert await mine.rows() == {}

    @pytest.mark.parametrize("ids", [[], [f"c{n}" for n in range(11)]])
    async def test_one_to_ten(self, mine, ids):
        assert (await mine.put(*ids)).status_code == 422

    async def test_google_not_answering(self, mine, google_list):
        google_list.side_effect = GoogleUnavailable("no")
        assert (await mine.get()).status_code == 503
        assert (await mine.put(FAMILY)).status_code == 503
        assert await mine.rows() == {}

    async def test_not_connected(self, client, db_session):
        headers, diary_id = await make_shared_diary(client, "cal-none@example.com")
        setup = Setup(client, db_session, headers, diary_id)
        assert (await setup.get()).json() == {"calendar": "none", "max": 10, "calendars": []}
        assert (await setup.put(MAIN)).status_code == 409
        await _connect(db_session, "cal-none@example.com", revoked_at=datetime.now(tz=UTC))
        assert (await setup.get()).json()["calendar"] == "lost"

    async def test_a_ticked_calendar_google_no_longer_lists_can_stay_or_go(
        self, mine, google_list
    ):
        await mine.choose(MAIN, FAMILY)
        google_list.return_value = LISTED[:1]
        body = (await mine.get()).json()
        assert [(c["id"], c["name"], c["selected"]) for c in body["calendars"]] == [
            (MAIN, "sam@example.com", True),
            (FAMILY, "Family", True),
        ]
        await mine.choose(MAIN, FAMILY)
        await mine.choose(MAIN)
        assert [c["id"] for c in (await mine.get()).json()["calendars"]] == [MAIN]
        assert (await mine.put(MAIN, FAMILY)).status_code == 422

    async def test_a_main_calendar_hidden_in_google_is_still_there(self, mine, google_list):
        """Left out, ticking another and saving would stop the main one without a word."""
        google_list.return_value = LISTED[1:]

        async def listed():
            calendars = (await mine.get()).json()["calendars"]
            return [(c["id"], c["selected"]) for c in calendars if c["main"] or c["selected"]]

        assert await listed() == [(MAIN, True)]
        await mine.choose(MAIN, FAMILY)
        assert sorted(await listed()) == [(FAMILY, True), (MAIN, True)]
        await mine.choose(FAMILY)
        assert await listed() == [(MAIN, False), (FAMILY, True)]
        await mine.choose(MAIN, FAMILY)
        assert (await mine.rows())[MAIN].enabled is True

    async def test_the_main_calendars_name_is_not_stored(self, mine):
        """It is the owner's email address."""
        await mine.choose(MAIN, FAMILY)
        rows = await mine.rows()
        assert (rows[MAIN].name, rows[FAMILY].name) == (None, "Family")

    async def test_ticking_one_scans_now_and_unticking_does_not(self, mine, queued_scan):
        await mine.choose(MAIN, FAMILY)
        queued_scan.assert_called_once_with(str(mine.id), triggered_by="manual")
        await mine.choose(MAIN)
        assert queued_scan.call_count == 1


class TestReading:
    async def test_two_calendars_scanned_twice_give_each_event_once(self, mine, drafts):
        await mine.name_rule(**SCANNED)
        await mine.choose(MAIN, FAMILY)
        rows = await mine.rows()
        rows[FAMILY].choose_past = False  # its past is another test's
        await mine.db.commit()
        both, party = event(1, id_="both"), event(2, id_="party")
        for _ in range(2):
            await mine.scan({MAIN: [both], FAMILY: [both, party]})
        assert await mine.drafted() == {"both", "party"}
        assert len(await mine.entries()) == 2
        assert drafts.delay.call_count == 2
        assert await mine.picker() == []

    async def test_only_the_ticked_ones_are_read(self, mine):
        await mine.choose(FAMILY)
        await mine.scan({FAMILY: []})
        assert mine.asked == [(FAMILY, None)]
        await mine.scan({FAMILY: []})
        assert mine.asked == [(FAMILY, f"token of {FAMILY}")]

    async def test_ticking_another_reads_nothing_again_from_the_main_one(self, mine):
        await mine.scan({MAIN: []})
        await mine.choose(MAIN, FAMILY)
        await mine.scan({MAIN: [], FAMILY: []})
        assert mine.asked == [(MAIN, "token of primary"), (FAMILY, None)]

    async def test_one_turned_off_keeps_its_entries_and_makes_no_more(self, mine):
        await mine.name_rule(**SCANNED)
        await mine.choose(MAIN, FAMILY)
        rows = await mine.rows()
        rows[FAMILY].choose_past = False
        await mine.db.commit()
        # One that makes an entry, one for the picker, and one that isn't over yet.
        soon = event(-0.5, id_="soon")
        await mine.scan(
            {MAIN: [], FAMILY: [event(1), event(3, title="Dentist", id_="dentist"), soon]}
        )
        assert await mine.drafted() == {"day-1"}
        assert await mine.picker() == ["Dentist"]

        await mine.choose(MAIN)
        assert await mine.picker() == []
        await mine.db.execute(
            update(Event)
            .where(Event.external_id == "soon")
            .values(occurred_at=_ago(0.1), ends_at=_ago(0.05))
        )
        await mine.db.commit()
        await mine.scan({MAIN: []})
        assert await mine.drafted() == {"day-1"}
        [entry] = await mine.entries()
        assert entry.deleted_at is None

        # Its events can't be picked by their id either.
        dentist = await mine.db.scalar(select(Event.id).where(Event.external_id == "dentist"))
        r = await mine.client.post(
            f"/v1/diaries/{mine.id}/entries/from-event",
            json={"event_id": str(dentist)},
            headers=mine.headers,
        )
        assert r.status_code == 404

        # On again the same day: nothing is lost.
        await mine.choose(MAIN, FAMILY)
        await mine.scan({MAIN: [], FAMILY: []})
        assert mine.asked[1] == (FAMILY, f"token of {FAMILY}")
        assert await mine.drafted() == {"day-1", "soon"}
        assert await mine.picker() == ["Dentist"]

    async def test_none_turned_on_reads_none(self, mine):
        """The page refuses this; the worker must not fall back to the main calendar."""
        await mine.choose(FAMILY)
        await mine.db.execute(update(DiaryCalendarFilter).values(enabled=False))
        await mine.db.commit()
        run = await mine.scan({})
        assert (mine.asked, run.status) == ([], "success")


class TestWhatWasThereBefore:
    """A calendar ticked later: the name rule's cap on past events (row 79)."""

    NEWEST = {f"day-{day}" for day in range(1, 6)}

    @pytest.mark.parametrize(("tier", "count"), [("plus", 5), ("free", 3)])
    async def test_thirty_past_matches_make_the_newest_few(self, mine, tier, count):
        await mine.db.execute(update(User).values(subscription_tier=tier))
        await mine.name_rule()
        await mine.scan({MAIN: []})
        await mine.choose(MAIN, FAMILY)
        past = [event(day) for day in range(1, 30)]
        newest = {f"day-{day}" for day in range(1, count + 1)}
        run = await mine.scan({MAIN: [], FAMILY: past})
        assert run.entries_created == count
        assert await mine.drafted() == newest
        assert len(await mine.picker()) == 29 - count

        await mine.scan({MAIN: [], FAMILY: past})
        assert await mine.drafted() == newest

    async def test_what_happens_after_that_is_drafted(self, mine):
        await mine.name_rule()
        await mine.scan({MAIN: []})
        await mine.choose(MAIN, FAMILY)
        await mine.scan({MAIN: [], FAMILY: [event(day) for day in range(1, 8)]})
        await mine.db.execute(
            update(DiaryCalendarFilter).values(past_until=_ago(0.5))
        )
        await mine.db.execute(update(AutoCreationRule).values(past_until=_ago(0.6)))
        await mine.db.commit()
        await mine.scan({MAIN: [], FAMILY: [event(0.1, id_="soon")]})
        assert await mine.drafted() == self.NEWEST | {"soon"}

    async def test_the_number_is_for_all_calendars_together(self, mine):
        await mine.name_rule()
        await mine.scan({MAIN: [event(day) for day in (1, 2, 3)]})
        await mine.choose(MAIN, FAMILY, SCHOOL)
        await mine.scan(
            {
                MAIN: [],
                FAMILY: [event(day, id_=f"f{day}") for day in (4, 6, 8)],
                SCHOOL: [event(day, id_=f"s{day}") for day in (5, 7, 9)],
            }
        )
        assert await mine.drafted() == {"day-1", "day-2", "day-3", "f4", "s5"}

    async def test_a_calendar_back_after_a_long_time_is_like_a_new_one(self, mine):
        await mine.name_rule(**SCANNED)
        await mine.scan({MAIN: []})
        await mine.choose(FAMILY)
        await mine.db.execute(
            update(DiaryCalendarFilter)
            .where(DiaryCalendarFilter.google_calendar_id == MAIN)
            .values(last_read_at=_ago(25))
        )
        await mine.db.commit()
        await mine.choose(MAIN, FAMILY)
        await mine.scan({MAIN: [event(day) for day in range(1, 20)], FAMILY: []})
        assert await mine.drafted() == self.NEWEST

    async def test_a_short_window_does_not_use_up_the_choice(self, mine):
        await mine.name_rule(**SCANNED)
        await mine.scan({MAIN: []})
        await mine.choose(MAIN, FAMILY)
        await mine.scan({MAIN: [], FAMILY: [event(1)]}, past_days=2)
        assert (await mine.rows())[FAMILY].choose_past is True
        await mine.scan({MAIN: [], FAMILY: [event(day) for day in range(1, 20)]})
        assert await mine.drafted() == self.NEWEST

    async def test_a_rule_the_owner_wrote_has_no_cap(self, mine):
        diary = await mine.db.get(Diary, mine.id)
        await _add_rule(mine.db, diary, name_condition("swims"))
        await mine.choose(MAIN, FAMILY)
        await mine.scan({MAIN: [], FAMILY: [event(day) for day in range(1, 10)]})
        assert len(await mine.drafted()) == 9


class TestOneFails:
    async def test_the_other_is_read_and_the_scan_says_so(self, mine):
        await mine.choose(MAIN, FAMILY)
        run = await mine.scan({MAIN: [event(1)], FAMILY: http_error(500)})
        assert run.status == "partial"
        assert [e["error_class"] for e in run.errors] == ["one_calendar_failed"]
        assert run.events_calendar == 1
        job = await mine.job()
        assert job.last_calendar_cursor == "token of primary"
        assert job.consecutive_failures == 1
        rows = await mine.rows()
        assert (rows[FAMILY].problem, rows[MAIN].problem) == ("failed", None)

        await mine.scan({MAIN: [], FAMILY: []})
        assert (await mine.rows())[FAMILY].problem is None
        assert (await mine.job()).consecutive_failures == 0

    @pytest.mark.parametrize("status", [403, 404])
    async def test_one_that_is_gone_waits_for_the_owner(self, mine, status):
        await mine.choose(MAIN, WORK)
        run = await mine.scan({MAIN: [], WORK: http_error(status)})
        assert [e["error_class"] for e in run.errors] == ["calendar_gone"]
        # People in the diary can read this: no name, no address, no Google error.
        assert "Boss" not in str(run.errors) and WORK not in str(run.errors)
        job = await mine.job()
        assert job.consecutive_failures == 0
        assert job.next_scan_after - job.last_scan_completed_at == timedelta(minutes=60)
        body = (await mine.get()).json()
        assert {c["id"]: c["problem"] for c in body["calendars"]}[WORK] == "gone"

        await mine.choose(MAIN)
        assert (await mine.scan({MAIN: []})).status == "success"

    async def test_a_rate_limit_is_not_gone(self, mine):
        await mine.choose(MAIN, WORK)
        run = await mine.scan({MAIN: [], WORK: http_error(403, "rateLimitExceeded")})
        assert [e["error_class"] for e in run.errors] == ["one_calendar_failed"]

    async def test_the_only_one_gone(self, mine):
        await mine.choose(WORK)
        run = await mine.scan({WORK: http_error(404)})
        assert [e["error_class"] for e in run.errors] == ["calendar_gone"]
        assert (await mine.job()).consecutive_failures == 0

    async def test_the_only_one_failing_is_kept_without_its_id(self, mine):
        """A calendar's id is often an email address: not in the scan's errors, nor the log."""
        await mine.choose(WORK)
        failed = http_error(500)
        failed.args = (f"Server error for url '{failed.request.url}'",)
        run = await mine.scan({WORK: failed})
        assert [e["detail"] for e in run.errors] == ["HTTPStatusError: 500"]
        assert WORK not in str(run.errors)

    async def test_a_refused_token_stops_the_scan(self, mine):
        await mine.choose(MAIN, FAMILY)
        run = await mine.scan({MAIN: http_error(401)})
        assert mine.asked == [(MAIN, None)]
        assert [e["error_class"] for e in run.errors] == ["HTTPStatusError"]
        assert {row.problem for row in (await mine.rows()).values()} == {None}

    async def test_the_first_choice_waits_for_the_one_that_failed(self, mine):
        """Row 76's note: the newest events may be in the calendar that failed."""
        rule = await mine.name_rule()
        await mine.choose(MAIN, FAMILY)
        old = [event(day) for day in range(10, 20)]
        new = [event(day) for day in range(1, 4)]
        await mine.scan({MAIN: old, FAMILY: http_error(500)})
        assert await mine.drafted() == set()
        await mine.scan({MAIN: [], FAMILY: new})
        assert await mine.drafted() == {"day-1", "day-2", "day-3", "day-10", "day-11"}
        await mine.db.refresh(rule)
        assert rule.past_until is not None

    async def test_but_not_for_ever(self, mine):
        await mine.name_rule()
        await mine.choose(MAIN, FAMILY)
        await mine.scan({MAIN: [event(day) for day in range(10, 13)], FAMILY: http_error(500)})
        await mine.scan({MAIN: [], FAMILY: http_error(500)})
        assert await mine.drafted() == set()
        await mine.scan({MAIN: [], FAMILY: http_error(500)})
        assert await mine.drafted() == {"day-10", "day-11", "day-12"}
        # The late one gets what is left of the five.
        await mine.scan({MAIN: [], FAMILY: [event(day) for day in range(1, 9)]})
        assert await mine.drafted() == {"day-10", "day-11", "day-12", "day-1", "day-2"}


async def test_a_backfill_reads_the_others_when_one_fails(mine):
    from datetime import date

    from app.models import BackfillRun

    await mine.choose(MAIN, WORK)
    run = BackfillRun(
        diary_id=mine.id,
        from_date=date(2026, 5, 4),
        to_date=date(2026, 5, 14),
        sources=["google_calendar"],
        status="pending",
    )
    mine.db.add(run)
    await mine.db.commit()
    asked = []

    async def fetch(calendar_id, *args, **kwargs):
        asked.append(calendar_id)
        if calendar_id == WORK:
            raise http_error(404)
        start = args[1]
        return [{"id": start, "summary": "Zoo", "start": {"dateTime": start}, "end": {}}]

    with (
        patch("app.workers.backfill._fetch_events_range", fetch),
        patch("asyncio.sleep", AsyncMock()),
    ):
        await tasks._backfill_diary(str(run.id))
    await mine.db.refresh(run)
    assert (run.status, run.events_ingested) == ("completed", 2)
    assert "One of your calendars couldn't be read" in run.error
    assert asked == [MAIN, WORK, MAIN]


async def test_hand_over_clears_the_choice(client, db_session, mine):
    from app.workers.hard_delete import hard_delete_user
    from tests.integration.test_handover import _delete_account, _make_due, _user

    invited = await invite(client, mine.headers, str(mine.id), "cal-next@example.com", "viewer")
    member = await register(client, "cal-next@example.com")
    assert (await accept(client, member, invited["token"])).status_code == 200
    await mine.choose(FAMILY, WORK)
    await mine.scan({FAMILY: [event(1)], WORK: []})
    next_owner = await _user(db_session, "cal-next@example.com")
    with patch("app.services.google_revoke.revoke_google_secret", AsyncMock()):
        await _delete_account(client, mine.headers, {str(mine.id): next_owner.id})
    await hard_delete_user(await _make_due(db_session, "cal-owner@example.com"))

    assert await mine.rows() == {}
    await _connect(db_session, "cal-next@example.com")
    await db_session.execute(
        update(Diary).where(Diary.id == mine.id).values(scan_enabled=True)
    )
    await db_session.commit()
    await mine.scan({MAIN: []})
    assert mine.asked == [(MAIN, None)]
    body = (await mine.get(member)).json()
    assert [c["id"] for c in body["calendars"] if c["selected"]] == [MAIN]
