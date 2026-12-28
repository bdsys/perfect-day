"""Row 140, part 2: the child's birthday, half birthday and first months among the special
days, on the diary page and in the bell. Holidays: test_special_days.py."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select, update

from app.models import Diary, DiaryPermission, Entry, SpecialDayChoice, User
from app.services.special_days import special_days_now
from app.workers.llm import title_for_ai
from tests.fixtures.factories import make_diary, make_entry, make_user, mark_due_for_hard_delete
from tests.integration.talk_helpers import auth, share

BIRTHDAY = {
    "day": "birthday",
    "name": "Emma’s birthday",
    "date": "2027-03-14",
    "childs": True,
    "monthly": False,
}


@pytest.fixture
def at(client) -> Callable[..., None]:
    def set_to(*parts: int) -> None:
        now = datetime(*parts, tzinfo=UTC)  # type: ignore[arg-type,misc]
        client._transport.app.dependency_overrides[special_days_now] = lambda: now

    set_to(2027, 3, 14, 19)
    return set_to


async def childs_diary(db, owner, born: date | None, name: str | None = "Emma", **more) -> Diary:
    diary = await make_diary(
        db, owner, name=f"{name or 'Our'} diary", timezone="America/Los_Angeles"
    )
    diary.subject_relation, diary.subject_name, diary.birth_date = "child", name, born
    for field, value in more.items():
        setattr(diary, field, value)
    await db.commit()
    return diary


@pytest.fixture
async def f(client, db_session, at) -> SimpleNamespace:
    """Sam (on Family) owns a diary about a child born on March 14, 2023; Uma edits it, Mary
    views it. It is noon on her fourth birthday."""
    owner = await make_user(db_session, display_name="Sam", subscription_tier="family")
    editor = await make_user(db_session, display_name="Uma")
    viewer = await make_user(db_session, display_name="Mary")
    stranger = await make_user(db_session, display_name="Eve")
    diary = await childs_diary(db_session, owner, date(2023, 3, 14))
    await share(db_session, diary, editor, role="editor")
    await share(db_session, diary, viewer)
    return SimpleNamespace(
        owner=owner, editor=editor, viewer=viewer, stranger=stranger, diary=diary
    )


async def suggested(client, who, diary) -> list[dict]:
    r = await client.get(f"/v1/diaries/{diary.id}/special-days", headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()["days"]


async def names(client, who, diary) -> list[str]:
    return [d["name"] for d in await suggested(client, who, diary)]


async def add(client, who, diary, day: str = "birthday"):
    return await client.post(
        f"/v1/diaries/{diary.id}/special-days/entry", json={"day": day}, headers=auth(who)
    )


async def turn(client, who, diary, day: str, on: bool):
    body = {"day": day, "on": on, "diary_id": str(diary.id)}
    return await client.put("/v1/special-days/choice", json=body, headers=auth(who))


async def skip(client, who, diary, on: str, skipped: bool = True, day: str = "birthday"):
    body = {"day": day, "date": on, "skipped": skipped, "diary_id": str(diary.id)}
    return await client.put("/v1/special-days/skip", json=body, headers=auth(who))


async def boxes(client, who, diary) -> dict[str, bool]:
    r = await client.get(f"/v1/diaries/{diary.id}/special-days/childs", headers=auth(who))
    assert r.status_code == 200, r.text
    return {d["day"]: d["on"] for d in r.json()["days"]}


async def bell(client, who) -> list[dict]:
    r = await client.get("/v1/bell", headers=auth(who))
    assert r.status_code == 200, r.text
    return [n for n in r.json()["notices"] if n["kind"] == "special_day"]


async def patch_diary(client, f, **body) -> None:
    r = await client.patch(f"/v1/diaries/{f.diary.id}", json=body, headers=auth(f.owner))
    assert r.status_code == 200, r.text


async def rows(db) -> list[tuple]:
    c = SpecialDayChoice
    found = await db.execute(select(c.user_id, c.diary_id, c.day, c.is_on, c.skipped_on))
    return [tuple(r) for r in found.all()]


# --- Offered --------------------------------------------------------------------------------


async def test_the_birthday_in_the_diarys_time_zone(client, f, at):
    at(2027, 3, 14, 7, 59)  # 11:59 pm on the 13th in Los Angeles
    assert await suggested(client, f.owner, f.diary) == []
    at(2027, 3, 14, 8)
    assert await suggested(client, f.owner, f.diary) == [BIRTHDAY]
    at(2027, 3, 18, 6, 59)  # daylight time began on the 14th
    assert await suggested(client, f.owner, f.diary) == [BIRTHDAY]
    at(2027, 3, 18, 7)
    assert await suggested(client, f.owner, f.diary) == []


async def test_who_is_offered_it(client, db_session, f):
    """An editor is offered it, and sent the birth date nowhere. A viewer gets a stranger's 404."""
    assert await suggested(client, f.editor, f.diary) == [BIRTHDAY]
    for who in (f.viewer, f.stranger):
        for r in (
            await client.get(f"/v1/diaries/{f.diary.id}/special-days", headers=auth(who)),
            await client.get(f"/v1/diaries/{f.diary.id}/special-days/childs", headers=auth(who)),
            await add(client, who, f.diary),
            await turn(client, who, f.diary, "birthday", False),
            await skip(client, who, f.diary, "2027-03-14"),
            await skip(client, who, f.diary, "2027-03-14", skipped=False),
        ):
            assert (r.status_code, r.json()["error"]["message"]) == (404, "not_found")
        assert await bell(client, who) == []
        listed = (await client.get("/v1/special-days", headers=auth(who))).json()
        assert listed["diaries"] == []
    assert await rows(db_session) == []
    for path in (
        "/v1/diaries",
        f"/v1/diaries/{f.diary.id}",
        f"/v1/diaries/{f.diary.id}/special-days",
        f"/v1/diaries/{f.diary.id}/special-days/childs",
        "/v1/special-days",
        "/v1/bell",
    ):
        assert "2023-03-14" not in (await client.get(path, headers=auth(f.editor))).text, path


async def test_an_editor_whose_owner_left_family_is_a_viewer(client, db_session, f):
    await db_session.execute(
        update(User).where(User.id == f.owner.id).values(subscription_tier="plus")
    )
    await db_session.commit()
    r = await client.get(f"/v1/diaries/{f.diary.id}/special-days", headers=auth(f.editor))
    assert r.status_code == 404
    assert (await turn(client, f.editor, f.diary, "birthday", False)).status_code == 404
    assert await bell(client, f.editor) == []


async def test_not_when_an_entry_covers_it(client, db_session, f):
    await make_entry(db_session, f.diary, entry_date=date(2027, 3, 14), status="just_us")
    assert await suggested(client, f.owner, f.diary) == []
    assert await bell(client, f.owner) == []


async def test_a_birthday_on_a_holiday(client, db_session, f, at):
    """Two rows, the child's first. One entry covers both."""
    diary = await childs_diary(db_session, f.owner, date(2023, 12, 25), "Noah")
    at(2027, 12, 25, 20)
    assert await names(client, f.owner, diary) == [
        "Noah’s birthday",
        "Christmas Day",
        "Christmas Eve",
    ]
    assert (await add(client, f.owner, diary)).status_code == 200
    assert await names(client, f.owner, diary) == ["Christmas Eve"]


async def test_the_day_of_birth_itself_and_the_months(client, db_session, f, at):
    diary = await childs_diary(db_session, f.owner, date(2027, 5, 31), None)
    for day in ("half_birthday", "first_year_months"):
        assert (await turn(client, f.owner, diary, day, True)).status_code == 204
    at(2027, 5, 31, 20)
    assert await names(client, f.owner, diary) == []
    at(2027, 6, 30, 20)
    assert await names(client, f.owner, diary) == ["1 month old"]
    [month] = await suggested(client, f.owner, diary)
    assert (month["day"], month["monthly"], month["childs"]) == ("first_year_months", True, True)
    # "Not this month" is about this one: the next is offered.
    r = await skip(client, f.owner, diary, "2027-06-30", day="first_year_months")
    assert r.status_code == 204
    assert await names(client, f.owner, diary) == []
    at(2027, 8, 1, 20)
    assert await names(client, f.owner, diary) == ["2 months old"]
    at(2027, 11, 30, 20)
    assert await names(client, f.owner, diary) == ["6 months old"]  # not "Half birthday" too
    at(2028, 5, 31, 20)
    assert "Birthday" in await names(client, f.owner, diary)


async def test_a_diary_not_about_a_child_or_without_a_date(client, db_session, f):
    for change in ({"birth_date": None}, {"subject_relation": "family"}):
        await db_session.execute(update(Diary).where(Diary.id == f.diary.id).values(**change))
        await db_session.commit()
        assert await suggested(client, f.owner, f.diary) == []
        assert await bell(client, f.owner) == []
        assert (await add(client, f.owner, f.diary)).status_code == 409


# --- Add entry ------------------------------------------------------------------------------


async def test_add_makes_a_draft_whose_title_the_ai_is_not_sent(client, db_session, f):
    r = await add(client, f.editor, f.diary)
    assert r.status_code == 200, r.text
    entry_id = r.json()["entry_id"]
    entry = await db_session.scalar(select(Entry))
    assert (entry.title, entry.entry_date, entry.status) == (
        "Emma’s birthday",
        date(2027, 3, 14),
        "draft",
    )
    assert entry.title_kept_from_ai == "Emma’s birthday"
    assert title_for_ai(entry) == ""

    async def patched(**body):
        r = await client.patch(f"/v1/entries/{entry_id}", json=body, headers=auth(f.owner))
        assert r.status_code == 200, r.text
        assert "title_kept_from_ai" not in r.json()
        await db_session.refresh(entry)
        return title_for_ai(entry)

    # The editor sends the title along with the words: still the app's own.
    assert await patched(title="Emma’s birthday", body_markdown="We had cake.") == ""
    # A new name for the child, or no birth date any more, leaves it the app's own too.
    await patch_diary(client, f, subject_name="Emmy", birth_date=None)
    assert await patched(entry_date="2027-03-15") == ""
    # Rewritten, it is their own words.
    assert await patched(title="Four candles") == "Four candles"
    assert await patched(title="Emma’s birthday") == ""


async def test_titles_that_are_sent_like_any_other(client, db_session, f, at):
    """One typed by hand, and a holiday's."""
    r = await client.post(
        f"/v1/diaries/{f.diary.id}/entries",
        json={
            "entry_date": "2027-03-10",
            "title": "Emma’s birthday",
            "title_kept_from_ai": "Emma’s birthday",  # not theirs to say
        },
        headers=auth(f.owner),
    )
    assert r.status_code == 201, r.text
    at(2027, 12, 24, 20)
    assert (await add(client, f.owner, f.diary, "christmas_eve")).status_code == 200
    entries = (await db_session.scalars(select(Entry).order_by(Entry.entry_date))).all()
    assert [title_for_ai(e) for e in entries] == ["Emma’s birthday", "Christmas Eve"]


# --- Chosen per diary, each person their own ------------------------------------------------


async def test_each_person_and_each_diary_has_its_own_choice(client, db_session, f):
    twin = await childs_diary(db_session, f.owner, date(2023, 3, 14), "Noah")
    assert (await turn(client, f.owner, f.diary, "birthday", False)).status_code == 204
    assert await suggested(client, f.owner, f.diary) == []
    assert await names(client, f.owner, twin) == ["Noah’s birthday"]
    assert await names(client, f.editor, f.diary) == ["Emma’s birthday"]
    assert (await boxes(client, f.owner, f.diary))["birthday"] is False
    assert (await boxes(client, f.owner, twin))["birthday"] is True
    assert (await boxes(client, f.editor, f.diary))["birthday"] is True
    assert (await turn(client, f.owner, f.diary, "birthday", True)).status_code == 204
    assert await rows(db_session) == []


async def test_the_boxes(client, db_session, f, at):
    # At four, the first year is over.
    assert await boxes(client, f.owner, f.diary) == {"birthday": True, "half_birthday": False}
    baby = await childs_diary(db_session, f.owner, date(2027, 1, 5), "Noah")
    await share(db_session, baby, f.editor, role="editor")
    assert len(await boxes(client, f.editor, baby)) == 3
    # Before there is a date the owner gets them, to show once it is typed; an editor doesn't.
    baby.birth_date = None
    await db_session.commit()
    assert len(await boxes(client, f.owner, baby)) == 3
    assert await boxes(client, f.editor, baby) == {}


async def test_the_list_in_profile_names_the_diaries(client, db_session, f):
    await make_diary(db_session, f.owner, name="Our garden", timezone="UTC")
    for who in (f.owner, f.editor):
        listed = (await client.get("/v1/special-days", headers=auth(who))).json()
        assert listed["diaries"] == [{"id": str(f.diary.id), "name": "Emma diary"}]
        assert "birthday" not in json.dumps(listed["groups"]).lower()


async def test_not_this_year(client, db_session, f, at):
    assert (await skip(client, f.owner, f.diary, "2027-03-14")).status_code == 204
    assert await suggested(client, f.owner, f.diary) == []
    assert await bell(client, f.owner) == []
    assert await names(client, f.editor, f.diary) == ["Emma’s birthday"]
    r = await skip(client, f.owner, f.diary, "2027-03-14", skipped=False)
    assert r.status_code == 204
    assert await suggested(client, f.owner, f.diary) == [BIRTHDAY]
    assert await rows(db_session) == []
    await skip(client, f.owner, f.diary, "2027-03-14")
    at(2028, 3, 14, 20)
    assert [d["date"] for d in await suggested(client, f.owner, f.diary)] == ["2028-03-14"]


async def test_only_the_day_on_the_card_can_be_skipped(client, db_session, f, at):
    """A birthday that isn't offered answers like any other wrong date."""
    at(2027, 6, 1, 20)
    for guess in ("2027-03-14", "2027-03-15", "2028-03-14"):
        r = await skip(client, f.editor, f.diary, guess)
        assert (r.status_code, r.json()["error"]["message"]) == (409, "day_is_over")
    assert await rows(db_session) == []


async def test_a_day_needs_its_own_kind_of_choice(client, db_session, f):
    """A birthday names its diary, a holiday has none."""
    h = auth(f.owner)
    did = str(f.diary.id)
    for path, body in (
        ("choice", {"day": "birthday", "on": False}),
        ("choice", {"day": "christmas_eve", "on": False, "diary_id": did}),
        ("skip", {"day": "birthday", "date": "2027-03-14", "skipped": True}),
        ("skip", {"day": "easter", "date": "2027-03-28", "skipped": True, "diary_id": did}),
    ):
        r = await client.put(f"/v1/special-days/{path}", json=body, headers=h)
        assert r.status_code == 404, body
    assert await rows(db_session) == []


# --- The birth date changes, and the diary changes hands ------------------------------------


@pytest.mark.parametrize(
    "change", [{"birth_date": "2023-03-13"}, {"birth_date": None}, {"subject_relation": "family"}]
)
async def test_a_new_birth_date_forgets_what_was_skipped(client, db_session, f, change):
    """A skipped birthday holds its day and month, which go with the birth date."""
    for who in (f.owner, f.editor):
        assert (await skip(client, who, f.diary, "2027-03-14")).status_code == 204
    r = await client.put(
        "/v1/special-days/skip",
        json={"day": "easter", "date": "2027-03-28", "skipped": True},
        headers=auth(f.owner),
    )
    assert r.status_code == 204
    await turn(client, f.editor, f.diary, "half_birthday", True)
    await patch_diary(client, f, name="Another name")  # the date stays, and so do they
    assert len(await rows(db_session)) == 4
    await patch_diary(client, f, **change)
    assert sorted(await rows(db_session), key=str) == sorted(
        [
            (f.owner.id, None, "easter", None, date(2027, 3, 28)),
            (f.editor.id, f.diary.id, "half_birthday", True, None),
        ],
        key=str,
    )
    moved = change.get("birth_date") == "2023-03-13"
    assert [d["date"] for d in await suggested(client, f.owner, f.diary)] == (
        ["2027-03-13"] if moved else []
    )


async def test_a_birth_date_changed_under_an_open_page(client, db_session, f):
    assert await suggested(client, f.owner, f.diary) == [BIRTHDAY]
    await patch_diary(client, f, birth_date="2023-09-01")
    assert (await add(client, f.owner, f.diary)).status_code == 409
    assert (await skip(client, f.owner, f.diary, "2027-03-14")).status_code == 409
    assert await db_session.scalar(select(func.count()).select_from(Entry)) == 0


async def test_a_diary_handed_over(client, db_session, f):
    """The new owner has their own choices, from when they were an editor. The old owner's go
    with their account."""
    from app.workers.hard_delete import hard_delete_user

    await turn(client, f.owner, f.diary, "birthday", False)
    await turn(client, f.editor, f.diary, "half_birthday", True)
    owner_id, editor_id, diary_id = f.owner.id, f.editor.id, f.diary.id
    f.editor.subscription_tier = "family"
    f.diary.handover_to_user_id = editor_id
    await db_session.commit()
    await mark_due_for_hard_delete(db_session, f.owner)
    await hard_delete_user(owner_id)
    db_session.expire_all()
    assert await rows(db_session) == [(editor_id, diary_id, "half_birthday", True, None)]
    editor = await db_session.get(User, editor_id)
    diary = await db_session.get(Diary, diary_id)
    assert diary.owner_user_id == editor_id
    assert await names(client, editor, diary) == ["Emma’s birthday"]
    assert await boxes(client, editor, diary) == {"birthday": True, "half_birthday": True}


async def test_choices_go_with_the_diary(client, db_session, f):
    await turn(client, f.owner, f.diary, "birthday", False)
    await turn(client, f.editor, f.diary, "half_birthday", True)
    await db_session.execute(Diary.__table__.delete().where(Diary.id == f.diary.id))
    await db_session.commit()
    assert await rows(db_session) == []


# --- The bell -------------------------------------------------------------------------------


async def test_the_bells_line_names_its_diary(client, db_session, f, at):
    """Twins with a diary each: a line each, though the day and even the words are the same."""
    for diary in (f.diary, await childs_diary(db_session, f.owner, date(2023, 3, 14), "Noah")):
        diary.subject_name = None
    await db_session.commit()
    lines = await bell(client, f.owner)
    assert sorted((n["diary_name"], n["special_day"]["name"]) for n in lines) == [
        ("Emma diary", "Birthday"),
        ("Noah diary", "Birthday"),
    ]
    assert all(n["diary_id"] for n in lines)
    assert lines[0]["special_day"] == {
        "name": "Birthday",
        "childs": True,
        "date": "2027-03-14",
        "is_today": True,
    }
    summary = await client.get("/v1/feed/summary", headers=auth(f.owner))
    assert summary.json()["new_notices"] == 2
    at(2027, 3, 15, 20)
    assert [n["special_day"]["is_today"] for n in await bell(client, f.owner)] == [False, False]


async def test_the_bell_for_an_editor_and_after_leaving(client, db_session, f):
    [line] = await bell(client, f.editor)
    assert (line["diary_id"], line["special_day"]["name"]) == (str(f.diary.id), "Emma’s birthday")
    await turn(client, f.editor, f.diary, "birthday", False)
    assert await bell(client, f.editor) == []
    assert len(await bell(client, f.owner)) == 1
    await turn(client, f.editor, f.diary, "birthday", True)
    await db_session.execute(
        DiaryPermission.__table__.delete().where(DiaryPermission.user_id == f.editor.id)
    )
    await db_session.commit()
    assert await bell(client, f.editor) == []


# --- Private --------------------------------------------------------------------------------


async def test_no_log_line_names_the_day(client, f, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    await suggested(client, f.owner, f.diary)
    await bell(client, f.owner)
    await boxes(client, f.owner, f.diary)
    await turn(client, f.owner, f.diary, "half_birthday", True)
    await skip(client, f.owner, f.diary, "2027-03-14")
    await skip(client, f.owner, f.diary, "2027-03-14", skipped=False)
    assert (await skip(client, f.owner, f.diary, "2027-03-13")).status_code == 409
    assert (await add(client, f.owner, f.diary)).status_code == 200
    await patch_diary(client, f, birth_date="2023-03-13")
    out = capsys.readouterr()
    logged = "\n".join([caplog.text, out.out, out.err]).lower()
    for word in ("birthday", "2027-03-1", "2023-03-1"):
        assert word not in logged, word
