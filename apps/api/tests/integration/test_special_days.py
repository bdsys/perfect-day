"""Row 140: entries suggested for special days, on the diary page and in the bell."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import asyncpg
import pytest
from sqlalchemy import event, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redact import safe_traceback
from app.models import (
    AiDraftJob,
    AiDraftSpend,
    Diary,
    DiaryPermission,
    Entry,
    SpecialDayChoice,
    User,
)
from app.services.special_day_list import DAYS
from app.services.special_days import special_days_now
from tests.fixtures.factories import make_diary, make_entry, make_user, mark_due_for_hard_delete
from tests.integration.talk_helpers import auth, share

HOLIDAY = {"childs": False, "monthly": False}
EVE = {"day": "christmas_eve", "name": "Christmas Eve", "date": "2027-12-24", **HOLIDAY}
CHRISTMAS = {"day": "christmas_day", "name": "Christmas Day", "date": "2027-12-25", **HOLIDAY}


@pytest.fixture
def at(client) -> Callable[..., None]:
    """at(2027, 12, 24, 18): the moment, in UTC, the special days are worked out for."""

    def set_to(*parts: int) -> None:
        now = datetime(*parts, tzinfo=UTC)  # type: ignore[arg-type,misc]
        client._transport.app.dependency_overrides[special_days_now] = lambda: now

    set_to(2027, 12, 24, 18)
    return set_to


@pytest.fixture
async def f(client, db_session, at) -> SimpleNamespace:
    """Sam (on Family) owns a diary in Los Angeles; Uma edits it, Mary views it, Eve isn't in
    it. It is Christmas Eve, 10 in the morning there."""
    owner = await make_user(db_session, display_name="Sam", subscription_tier="family")
    editor = await make_user(db_session, display_name="Uma")
    viewer = await make_user(db_session, display_name="Mary")
    stranger = await make_user(db_session, display_name="Eve")
    diary = await make_diary(db_session, owner, name="Nora's Diary", timezone="America/Los_Angeles")
    await share(db_session, diary, editor, role="editor")
    await share(db_session, diary, viewer)
    return SimpleNamespace(
        owner=owner, editor=editor, viewer=viewer, stranger=stranger, diary=diary
    )


async def suggested(client, who, diary) -> list[dict]:
    r = await client.get(f"/v1/diaries/{diary.id}/special-days", headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()["days"]


async def add(client, who, diary, day: str = "christmas_eve"):
    return await client.post(
        f"/v1/diaries/{diary.id}/special-days/entry", json={"day": day}, headers=auth(who)
    )


async def turn(client, who, day: str, on: bool) -> None:
    r = await client.put("/v1/special-days/choice", json={"day": day, "on": on}, headers=auth(who))
    assert r.status_code == 204, r.text


async def skip(client, who, day: str, on: str, skipped: bool = True) -> None:
    body = {"day": day, "date": on, "skipped": skipped}
    r = await client.put("/v1/special-days/skip", json=body, headers=auth(who))
    assert r.status_code == 204, r.text


async def listed(client, who) -> dict[str, dict]:
    r = await client.get("/v1/special-days", headers=auth(who))
    assert r.status_code == 200, r.text
    return {d["day"]: d for g in r.json()["groups"] for d in g["days"]}


async def bell(client, who) -> list[dict]:
    r = await client.get("/v1/bell", headers=auth(who))
    assert r.status_code == 200, r.text
    return [n for n in r.json()["notices"] if n["kind"] == "special_day"]


async def badge(client, who) -> int:
    return (await client.get("/v1/feed/summary", headers=auth(who))).json()["new_notices"]


async def rows(db) -> list[tuple]:
    found = await db.execute(
        select(SpecialDayChoice.day, SpecialDayChoice.is_on, SpecialDayChoice.skipped_on)
    )
    return [tuple(r) for r in found.all()]


# --- The card: when -------------------------------------------------------------------------


async def test_the_day_and_three_after_in_the_diarys_time_zone(client, f, at):
    at(2027, 12, 24, 7, 59)  # 11:59 pm on the 23rd in Los Angeles
    assert await suggested(client, f.owner, f.diary) == []
    at(2027, 12, 24, 8)
    assert await suggested(client, f.owner, f.diary) == [EVE]
    at(2027, 12, 25, 8)
    assert await suggested(client, f.owner, f.diary) == [CHRISTMAS, EVE]
    at(2027, 12, 28, 7, 59)
    assert await suggested(client, f.owner, f.diary) == [CHRISTMAS, EVE]
    at(2027, 12, 28, 8)
    assert await suggested(client, f.owner, f.diary) == [CHRISTMAS]
    at(2027, 12, 29, 8)
    assert await suggested(client, f.owner, f.diary) == []


async def test_new_years_eve_is_still_offered_in_january(client, db_session, f, at):
    at(2027, 1, 3, 20)
    assert [(d["day"], d["date"]) for d in await suggested(client, f.owner, f.diary)] == [
        ("new_years_day", "2027-01-01"),
        ("new_years_eve", "2026-12-31"),
    ]
    # Skipping it in January is about the year that ended: it is back this December.
    await skip(client, f.owner, "new_years_eve", "2026-12-31")
    assert [d["day"] for d in await suggested(client, f.owner, f.diary)] == ["new_years_day"]
    at(2027, 12, 31, 20)
    assert [d["day"] for d in await suggested(client, f.owner, f.diary)] == ["new_years_eve"]


@pytest.mark.parametrize("status", ["draft", "published", "just_us"])
async def test_not_when_an_entry_covers_the_day(client, db_session, f, status):
    entry = await make_entry(db_session, f.diary, entry_date=date(2027, 12, 24), status=status)
    assert await suggested(client, f.owner, f.diary) == []
    assert await bell(client, f.owner) == []
    # In the trash it covers nothing.
    entry.deleted_at = datetime.now(UTC)
    await db_session.commit()
    assert await suggested(client, f.owner, f.diary) == [EVE]


async def test_an_entry_over_several_days_covers_each(client, db_session, f, at):
    entry = await make_entry(db_session, f.diary, entry_date=date(2027, 12, 20))
    entry.entry_end_date = date(2027, 12, 24)
    await db_session.commit()
    at(2027, 12, 25, 18)
    assert await suggested(client, f.owner, f.diary) == [CHRISTMAS]
    [line] = await bell(client, f.owner)
    assert line["special_day"]["name"] == "Christmas Day"


async def test_just_for_us_tells_an_editor_nothing_new(client, db_session, f):
    """No suggestion means there is an entry. Everyone who is ever sent a suggestion can see
    that entry anyway; whoever can't see it gets the same 404 with and without one."""
    url = f"/v1/diaries/{f.diary.id}/special-days"
    before = [(await client.get(url, headers=auth(w))).status_code for w in (f.viewer, f.stranger)]
    entry = await make_entry(db_session, f.diary, entry_date=date(2027, 12, 24), status="just_us")
    assert await suggested(client, f.editor, f.diary) == []
    r = await client.get(f"/v1/entries/{entry.id}", headers=auth(f.editor))
    assert r.status_code == 200
    after = [(await client.get(url, headers=auth(w))).status_code for w in (f.viewer, f.stranger)]
    assert before == after == [404, 404]
    assert await bell(client, f.viewer) == []


# --- The card: who --------------------------------------------------------------------------


async def test_owner_and_editors_only(client, db_session, f):
    assert await suggested(client, f.owner, f.diary) == [EVE]
    assert await suggested(client, f.editor, f.diary) == [EVE]
    for who in (f.viewer, f.stranger):
        r = await client.get(f"/v1/diaries/{f.diary.id}/special-days", headers=auth(who))
        assert r.status_code == 404
        assert (await add(client, who, f.diary)).status_code == 404
        assert await bell(client, who) == []
        assert await badge(client, who) == 0
    assert (await client.get(f"/v1/diaries/{f.diary.id}/special-days")).status_code == 401
    assert await db_session.scalar(select(func.count()).select_from(Entry)) == 0


async def test_an_editor_whose_owner_left_family_is_a_viewer(client, db_session, f):
    await db_session.execute(
        update(User).where(User.id == f.owner.id).values(subscription_tier="plus")
    )
    await db_session.commit()
    r = await client.get(f"/v1/diaries/{f.diary.id}/special-days", headers=auth(f.editor))
    assert r.status_code == 404
    assert await bell(client, f.editor) == []
    assert await suggested(client, f.owner, f.diary) == [EVE]


async def test_nothing_on_a_read_only_diary(client, db_session, f):
    second = await make_diary(db_session, f.owner, name="Second", timezone="UTC")
    second.owned_since = datetime.now(UTC) + timedelta(minutes=1)
    await db_session.execute(
        update(User).where(User.id == f.owner.id).values(subscription_tier="free")
    )
    await db_session.commit()
    assert await suggested(client, f.owner, second) == []
    r = await add(client, f.owner, second)
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "tier_limit"
    [line] = await bell(client, f.owner)
    assert line["diary_id"] == str(f.diary.id)


# --- Add entry ------------------------------------------------------------------------------


async def test_add_makes_one_ordinary_draft_and_no_ai_call(client, db_session, f):
    r = await add(client, f.editor, f.diary)
    assert r.status_code == 200, r.text
    entry = await db_session.scalar(select(Entry))
    assert r.json() == {"entry_id": str(entry.id)}
    assert (entry.title, entry.entry_date, entry.entry_end_date) == (
        "Christmas Eve",
        date(2027, 12, 24),
        None,
    )
    assert (entry.status, entry.created_by, entry.creation_source) == ("draft", "manual", "manual")
    assert entry.created_by_user_id == f.editor.id
    assert not entry.body_markdown
    for table in (AiDraftJob, AiDraftSpend):
        assert await db_session.scalar(select(func.count()).select_from(table)) == 0
    assert await suggested(client, f.owner, f.diary) == []


async def test_two_taps_or_a_repeat_make_one_draft(client, db_session, f):
    answers = await asyncio.gather(*[add(client, f.owner, f.diary) for _ in range(4)])
    assert [r.status_code for r in answers] == [200] * 4
    again = await add(client, f.owner, f.diary)
    assert len({r.json()["entry_id"] for r in [*answers, again]}) == 1
    assert await db_session.scalar(select(func.count()).select_from(Entry)) == 1


async def test_add_opens_the_entry_a_scan_made_meanwhile(client, db_session, f):
    entry = await make_entry(
        db_session, f.diary, entry_date=date(2027, 12, 24), title="Dinner at Grandma's"
    )
    assert (await add(client, f.owner, f.diary)).json() == {"entry_id": str(entry.id)}


async def test_add_after_the_last_day_or_for_no_such_day(client, db_session, f, at):
    at(2027, 12, 28, 8)  # the page lay open since yesterday
    assert (await add(client, f.owner, f.diary)).status_code == 409
    r = await add(client, f.owner, f.diary, "no_such_day")
    assert r.status_code == 404
    assert await db_session.scalar(select(func.count()).select_from(Entry)) == 0


# --- Not this year, don't suggest again, and the list ---------------------------------------


async def test_not_this_year_is_back_next_year_and_can_be_undone(client, db_session, f, at):
    await skip(client, f.owner, "christmas_eve", "2027-12-24")
    assert await suggested(client, f.owner, f.diary) == []
    assert await bell(client, f.owner) == []
    assert await rows(db_session) == [("christmas_eve", None, date(2027, 12, 24))]
    await skip(client, f.owner, "christmas_eve", "2027-12-24", skipped=False)
    assert await suggested(client, f.owner, f.diary) == [EVE]
    assert await rows(db_session) == []
    await skip(client, f.owner, "christmas_eve", "2027-12-24")
    at(2028, 12, 24, 18)
    assert [d["date"] for d in await suggested(client, f.owner, f.diary)] == ["2028-12-24"]


async def test_not_this_year_when_a_day_comes_twice(client, f, at):
    """Eid al-Fitr falls on January 2 and December 23, 2033."""
    await turn(client, f.owner, "eid_al_fitr", True)
    at(2033, 1, 2, 20)
    await skip(client, f.owner, "eid_al_fitr", "2033-01-02")
    assert "eid_al_fitr" not in [d["day"] for d in await suggested(client, f.owner, f.diary)]
    at(2033, 12, 23, 20)
    assert [d["day"] for d in await suggested(client, f.owner, f.diary)] == ["eid_al_fitr"]


async def test_never_again_holds_and_the_list_brings_it_back(client, db_session, f, at):
    await turn(client, f.owner, "christmas_eve", False)
    assert (await listed(client, f.owner))["christmas_eve"]["on"] is False
    at(2028, 12, 25, 18)
    assert [d["day"] for d in await suggested(client, f.owner, f.diary)] == ["christmas_day"]
    assert [n["special_day"]["name"] for n in await bell(client, f.owner)] == ["Christmas Day"]
    await turn(client, f.owner, "christmas_eve", True)
    assert await rows(db_session) == []  # as the list has it: nothing to remember
    assert len(await suggested(client, f.owner, f.diary)) == 2


async def test_ticking_a_day_in_the_list_takes_back_not_this_year(client, db_session, f):
    await turn(client, f.owner, "kwanzaa", True)
    await skip(client, f.owner, "kwanzaa", "2027-12-26")
    assert await rows(db_session) == [("kwanzaa", True, date(2027, 12, 26))]
    await skip(client, f.owner, "kwanzaa", "2027-12-26", skipped=False)
    assert await rows(db_session) == [("kwanzaa", True, None)]  # still on
    await skip(client, f.owner, "kwanzaa", "2027-12-26")
    await turn(client, f.owner, "kwanzaa", True)
    assert await rows(db_session) == [("kwanzaa", True, None)]
    await turn(client, f.owner, "kwanzaa", False)
    assert await rows(db_session) == []


async def test_the_list_and_whose_it_is(client, f):
    days = await listed(client, f.owner)
    assert list(days) == list(DAYS)
    assert days["christmas_eve"] == {
        "day": "christmas_eve",
        "name": "Christmas Eve",
        "next_date": "2027-12-24",
        "on": True,
    }
    assert (days["diwali"]["on"], days["diwali"]["next_date"]) == (False, "2028-10-17")
    # One person's choices are nobody else's, in the same diary too.
    await turn(client, f.owner, "diwali", True)
    await turn(client, f.owner, "christmas_eve", False)
    for who in (f.editor, f.viewer, f.stranger):
        theirs = await listed(client, who)
        assert (theirs["diwali"]["on"], theirs["christmas_eve"]["on"]) == (False, True)
    assert await suggested(client, f.editor, f.diary) == [EVE]
    assert await suggested(client, f.owner, f.diary) == []


async def test_what_is_not_a_day_is_refused(client, db_session, f):
    calls = [
        ("choice", {"day": "nope", "on": True}),
        ("skip", {"day": "nope", "date": "2027-12-24", "skipped": True}),
        ("skip", {"day": "christmas_eve", "date": "2027-12-23", "skipped": True}),
    ]
    for path, body in calls:
        r = await client.put(f"/v1/special-days/{path}", json=body, headers=auth(f.owner))
        assert r.status_code == 404, body
    for path in ("choice", "skip"):
        assert (await client.put(f"/v1/special-days/{path}", json={})).status_code == 401
    assert (await client.get("/v1/special-days")).status_code == 401
    assert await rows(db_session) == []


# --- The bell -------------------------------------------------------------------------------


async def test_the_bells_line(client, f, at):
    [line] = await bell(client, f.owner)
    assert line == {
        "kind": "special_day",
        "entry_id": None,
        "entry_title": None,
        "diary_id": str(f.diary.id),
        "diary_name": "Nora's Diary",
        "drafts": 0,
        "shares_at": None,
        "people": 0,
        "photos": 0,
        "entries": 0,
        "can_come_back": False,
        "page_title": None,
        "page_path": None,
        "comment_id": None,
        "special_day": {
            "name": "Christmas Eve",
            "childs": False,
            "date": "2027-12-24",
            "is_today": True,
        },
        "names": [],
        "reactions": [],
        "at": "2027-12-24T08:00:00Z",  # midnight in Los Angeles
        "is_new": True,
    }
    assert await badge(client, f.owner) == 1
    at(2027, 12, 25, 18)
    lines = await bell(client, f.owner)
    assert [(n["special_day"]["name"], n["special_day"]["is_today"]) for n in lines] == [
        ("Christmas Day", True),
        ("Christmas Eve", False),
    ]
    await add(client, f.owner, f.diary)
    assert [n["special_day"]["name"] for n in await bell(client, f.owner)] == ["Christmas Day"]


async def test_opening_the_bell_makes_the_line_old_not_gone(client, db_session, f):
    seen = datetime(2027, 12, 24, 9, tzinfo=UTC)
    await db_session.execute(update(User).where(User.id == f.owner.id).values(bell_seen_at=seen))
    await db_session.commit()
    [line] = await bell(client, f.owner)
    assert line["is_new"] is False
    assert await badge(client, f.owner) == 0


async def test_one_line_a_day_for_all_diaries(client, db_session, f):
    second = await make_diary(db_session, f.owner, name="Leo's Diary", timezone="UTC")
    [line] = await bell(client, f.owner)
    assert (line["diary_id"], line["diary_name"]) == (None, None)  # opens the list of diaries
    assert line["at"] == "2027-12-24T00:00:00Z"  # where the day began first
    assert await badge(client, f.owner) == 1
    await add(client, f.owner, f.diary)
    [line] = await bell(client, f.owner)
    assert line["diary_id"] == str(second.id)
    await add(client, f.owner, second)
    assert await bell(client, f.owner) == []


async def test_diaries_in_different_time_zones(client, db_session, f, at):
    await make_diary(db_session, f.owner, name="Far away", timezone="Pacific/Auckland")
    at(2027, 12, 24, 12)  # the 25th in Auckland, still the 24th in Los Angeles
    lines = await bell(client, f.owner)
    assert [(n["special_day"]["name"], n["diary_name"]) for n in lines] == [
        ("Christmas Day", "Far away"),
        ("Christmas Eve", None),
    ]


async def test_diary_notifications_off_leaves_the_card(client, db_session, f):
    r = await client.patch("/v1/auth/me", json={"notify_diary": False}, headers=auth(f.owner))
    assert r.status_code == 200, r.text
    assert await bell(client, f.owner) == []
    assert await badge(client, f.owner) == 0
    assert await suggested(client, f.owner, f.diary) == [EVE]


async def test_a_deleted_diary_and_one_you_left_say_nothing(client, db_session, f):
    await db_session.execute(
        DiaryPermission.__table__.delete().where(DiaryPermission.user_id == f.editor.id)
    )
    await db_session.commit()
    assert await bell(client, f.editor) == []
    await db_session.execute(
        update(Diary).where(Diary.id == f.diary.id).values(deleted_at=datetime.now(UTC))
    )
    await db_session.commit()
    assert await bell(client, f.owner) == []
    r = await client.get(f"/v1/diaries/{f.diary.id}/special-days", headers=auth(f.owner))
    assert r.status_code == 404


async def test_the_number_of_queries_does_not_grow(client, db_session, f, at):
    import app.core.database as db_module

    async def queries(path: str) -> int:
        seen: list[str] = []

        def count(conn, cur, statement, *args):
            seen.append(statement)

        engine = db_module._engine.sync_engine
        event.listen(engine, "before_cursor_execute", count)
        try:
            assert (await client.get(path, headers=auth(f.owner))).status_code == 200
        finally:
            event.remove(engine, "before_cursor_execute", count)
        return len(seen)

    at(2027, 12, 25, 18)
    one = [await queries("/v1/bell"), await queries("/v1/feed/summary")]
    for i in range(3):
        other = await make_user(db_session, subscription_tier="family")
        theirs = await make_diary(db_session, other, name=f"Theirs {i}", timezone="UTC")
        await share(db_session, theirs, f.owner, role="editor")
        await make_entry(db_session, theirs, entry_date=date(2027, 12, 24))
    many = [await queries("/v1/bell"), await queries("/v1/feed/summary")]
    assert one == many
    at(2027, 7, 20, 18)  # nothing near: only whose birthday it could be
    assert await queries("/v1/bell") == one[0] - 3


# --- Private --------------------------------------------------------------------------------


async def test_choices_go_when_the_account_is_erased_not_before(client, db_session, f):
    from app.workers.hard_delete import hard_delete_user

    await turn(client, f.owner, "purim", True)
    await turn(client, f.editor, "purim", True)
    editor_id = f.editor.id
    # Deleted, and restored in its 7 days: still there.
    r = await client.request("DELETE", "/v1/auth/account", headers=auth(f.editor))
    assert r.status_code == 200, r.text
    assert len(await rows(db_session)) == 2
    r = await client.post("/v1/auth/account/restore", headers=auth(f.editor))
    assert r.status_code == 204, r.text
    assert (await listed(client, f.editor))["purim"]["on"] is True

    await db_session.refresh(f.editor)
    await mark_due_for_hard_delete(db_session, f.editor)
    await hard_delete_user(editor_id)
    left = (await db_session.scalars(select(SpecialDayChoice.user_id))).all()
    assert left == [f.owner.id]


async def test_no_log_line_names_a_day(client, db_session, f, at, caplog, capsys):
    """Keys, names and dates of the days, on every path that handles one, errors included."""
    caplog.set_level(logging.DEBUG)
    at(2027, 3, 23, 20)
    await turn(client, f.owner, "purim", True)
    await turn(client, f.owner, "easter", False)
    assert [d["day"] for d in await suggested(client, f.owner, f.diary)] == ["purim"]
    await skip(client, f.owner, "purim", "2027-03-23")
    await skip(client, f.owner, "purim", "2027-03-23", skipped=False)
    assert len(await bell(client, f.owner)) == 1
    await badge(client, f.owner)
    await listed(client, f.owner)
    assert (await add(client, f.owner, f.diary, "purim")).status_code == 200
    assert (await add(client, f.owner, f.diary, "yom_kippur")).status_code == 409
    bad = {"day": "purim", "on": "perhaps"}
    r = await client.put("/v1/special-days/choice", json=bad, headers=auth(f.owner))
    assert r.status_code == 422

    out = capsys.readouterr()
    logged = "\n".join([caplog.text, out.out, out.err]).lower()
    for key, day in DAYS.items():
        for word in (key, day.name.lower()):
            assert word not in logged, word
    assert "2027-03-23" not in logged


async def test_a_failed_save_does_not_log_the_day(client, f, at):
    """A save that fails has the saved values in its error, and the server logs a traceback
    of it: outside dev and test the one safe_traceback makes (row 78)."""
    at(2027, 3, 23, 20)

    async def commit(self):
        await self.flush()
        orig = asyncpg.CheckViolationError.new(
            {
                "M": 'new row for relation "special_day_choices" violates check constraint "ck_x"',
                "D": "Failing row contains (purim, Purim, 2027-03-23).",
                "C": "23514",
                "S": "ERROR",
            }
        )
        # Not in the `raise` line itself: a traceback quotes that.
        saved = ("purim", "Purim")
        raise IntegrityError("INSERT INTO x (day, title) VALUES ($1, $2)", saved, orig)

    calls = [
        ("PUT", "/v1/special-days/choice", {"day": "purim", "on": True}),
        ("PUT", "/v1/special-days/skip", {"day": "purim", "date": "2027-03-23", "skipped": True}),
        ("POST", f"/v1/diaries/{f.diary.id}/special-days/entry", {"day": "purim"}),
    ]
    for method, path, body in calls:
        with patch.object(AsyncSession, "commit", commit), pytest.raises(IntegrityError) as failed:
            await client.request(method, path, json=body, headers=auth(f.owner))
        assert "purim" in str(failed.value)  # so there was something to keep out
        logged = safe_traceback(failed.value).lower()
        assert "integrityerror" in logged
        assert "purim" not in logged and "2027-03-23" not in logged, path


async def test_no_address_holds_a_day(client):
    """Addresses reach access logs, so a day is only ever in a body."""
    paths = [p for p in client._transport.app.openapi()["paths"] if "special-days" in p]
    assert sorted(paths) == [
        "/v1/diaries/{diary_id}/special-days",
        "/v1/diaries/{diary_id}/special-days/childs",
        "/v1/diaries/{diary_id}/special-days/entry",
        "/v1/special-days",
        "/v1/special-days/choice",
        "/v1/special-days/skip",
    ]


async def test_nobody_else_is_told_what_someone_chose(client, f):
    """The owner's choices are in none of the answers about the owner or the diary."""
    await turn(client, f.owner, "purim", True)
    for path in (
        f"/v1/diaries/{f.diary.id}",
        "/v1/diaries",
        "/v1/bell",
        "/v1/feed/summary",
        "/v1/special-days",
    ):
        r = await client.get(path, headers=auth(f.editor))
        assert r.status_code == 200
        body = r.json()
        if path == "/v1/special-days":
            body = [d for g in body["groups"] for d in g["days"] if d["on"]]
        assert "purim" not in json.dumps(body).lower(), path
