"""P-1: "On this day": entries from this date in earlier years, on the Feed and on a diary."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import delete, event

from app.core.security import create_access_token
from app.models import Diary, DiaryPermission, Entry
from tests.fixtures.factories import (
    make_diary,
    make_entry,
    make_entry_photo,
    make_photo,
    make_user,
)

FEED = "/v1/feed/on-this-day"
NOTHING = {"kind": "years", "memories": []}


def _auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(str(user.id))}"}


def _on(diary) -> str:
    return f"/v1/diaries/{diary.id}/on-this-day"


async def _share(db, diary, user, role="viewer") -> None:
    db.add(DiaryPermission(diary_id=diary.id, user_id=user.id, role=role))
    await db.commit()


async def _published(db, diary, day: date, *, photo_of=None, **fields) -> Entry:
    e = await make_entry(db, diary, entry_date=day, status="published")
    e.published_at = datetime(2026, 12, 1, tzinfo=UTC)
    for k, v in fields.items():
        setattr(e, k, v)
    if photo_of is not None:
        await make_entry_photo(db, entry=e, photo=await make_photo(db, user=photo_of))
    await db.commit()
    return e


@pytest.fixture
def clock(monkeypatch):
    def at(*parts: int) -> None:
        now = datetime(*parts, tzinfo=UTC)
        monkeypatch.setattr("app.routers.v1.on_this_day._now", lambda: now)

    at(2026, 12, 22, 12)
    return at


@pytest.fixture
async def family(client, db_session, clock):
    owner = await make_user(db_session, display_name="Sam", subscription_tier="family")
    member = await make_user(db_session, display_name="Mary")
    diary = await make_diary(db_session, owner, name="Nora's Diary", timezone="UTC")
    await _share(db_session, diary, member)
    return owner, member, diary


async def _get(client, path, user) -> dict:
    r = await client.get(path, headers=_auth(user))
    assert r.status_code == 200, r.text
    return r.json()


async def _ids(client, path, user) -> list[str]:
    return [m["id"] for m in (await _get(client, path, user))["memories"]]


async def test_earlier_years_closest_first_for_member_and_owner(client, db_session, family):
    owner, member, diary = family
    old = await _published(db_session, diary, date(2023, 12, 22))
    last = await _published(db_session, diary, date(2025, 12, 22))
    for near in (date(2025, 12, 21), date(2025, 12, 23), date(2026, 12, 22), date(2025, 11, 22)):
        await _published(db_session, diary, near)
    for path, user in ((FEED, member), (_on(diary), owner), (_on(diary), member)):
        body = await _get(client, path, user)
        assert body["kind"] == "years"
        assert [(m["id"], m["years_ago"]) for m in body["memories"]] == [
            (str(last.id), 1),
            (str(old.id), 3),
        ]


async def test_only_what_the_person_can_already_read(client, db_session, family):
    owner, _, shared = family
    editor = await make_user(db_session)
    await _share(db_session, shared, editor, role="editor")
    day = date(2025, 12, 22)
    own = await make_diary(db_session, editor, name="Own", timezone="UTC")
    unshared = await make_diary(db_session, owner, name="Not shared", timezone="UTC")
    trashed = await make_diary(db_session, owner, name="Trash", timezone="UTC")
    await _share(db_session, trashed, editor)
    shown = await _published(db_session, shared, day)
    await make_entry(db_session, shared, entry_date=day)  # a draft: not for the owner either
    await _published(db_session, shared, day, deleted_at=datetime.now(UTC))
    mine = await _published(db_session, own, day)
    await _published(db_session, unshared, day)
    await _published(db_session, trashed, day)
    (await db_session.get(Diary, trashed.id)).deleted_at = datetime.now(UTC)
    await db_session.commit()

    assert await _ids(client, FEED, editor) == [str(shown.id)]
    assert await _ids(client, FEED, owner) == []  # your own diaries are not in your Feed
    assert await _ids(client, _on(shared), owner) == [str(shown.id)]
    assert await _ids(client, _on(own), editor) == [str(mine.id)]
    for path in (_on(unshared), _on(trashed)):
        assert (await client.get(path, headers=_auth(editor))).status_code == 404


async def test_removed_member_gets_nothing(client, db_session, family):
    _, member, diary = family
    await _published(db_session, diary, date(2025, 12, 22))
    await db_session.execute(delete(DiaryPermission).where(DiaryPermission.user_id == member.id))
    await db_session.commit()
    assert await _get(client, FEED, member) == NOTHING
    assert (await client.get(_on(diary), headers=_auth(member))).status_code == 404


async def test_needs_sign_in(client, family):
    for path in (FEED, _on(family[2])):
        assert (await client.get(path)).status_code == 401


async def test_today_is_the_diarys_own_day(client, db_session, family, clock):
    owner, member, utc = family
    west = await make_diary(db_session, owner, name="West", timezone="America/Los_Angeles")
    await _share(db_session, west, member)
    made = {}
    for diary in (utc, west):
        for d in (22, 23):
            e = await _published(db_session, diary, date(2025, 12, d))
            made[diary.id, d] = str(e.id)
    clock(2026, 12, 23, 7, 59)  # 23:59 on the 22nd in Los Angeles
    assert set(await _ids(client, FEED, member)) == {made[utc.id, 23], made[west.id, 22]}
    clock(2026, 12, 23, 8, 0)
    assert set(await _ids(client, FEED, member)) == {made[utc.id, 23], made[west.id, 23]}


async def test_an_entry_over_several_days_counts_on_each(client, db_session, family, clock):
    _, member, diary = family
    trip = await _published(db_session, diary, date(2024, 12, 30), entry_end_date=date(2025, 1, 2))
    for now, years in (
        ((2026, 12, 29), None),
        ((2026, 12, 30), 2),
        ((2026, 12, 31), 2),
        ((2027, 1, 2), 2),
        ((2027, 1, 3), None),
    ):
        clock(*now, 12)
        got = [(m["id"], m["years_ago"]) for m in (await _get(client, FEED, member))["memories"]]
        assert got == ([] if years is None else [(str(trip.id), years)]), now


async def test_29_february(client, db_session, family, clock):
    _, member, diary = family
    leap = await _published(db_session, diary, date(2024, 2, 29))
    day_before = await _published(db_session, diary, date(2024, 2, 28))
    both = await _published(db_session, diary, date(2020, 2, 28), entry_end_date=date(2020, 2, 29))
    clock(2027, 2, 28, 12)
    assert await _ids(client, FEED, member) == [str(e.id) for e in (leap, day_before, both)]
    clock(2027, 3, 1, 12)
    assert await _ids(client, FEED, member) == []
    clock(2028, 2, 28, 12)
    assert await _ids(client, FEED, member) == [str(day_before.id), str(both.id)]
    clock(2028, 2, 29, 12)
    assert await _ids(client, FEED, member) == [str(leap.id), str(both.id)]


async def test_answer_holds_only_what_the_card_shows(client, db_session, family):
    owner, member, diary = family
    e = await _published(
        db_session, diary, date(2025, 12, 22),
        lat=47.6, lon=-122.3, location_name="Seattle", body_markdown="A secret story",
    )  # fmt: skip
    gone, second, first = [
        await make_photo(db_session, user=owner, lat=47.6, lon=-122.3) for _ in range(3)
    ]
    gone.deleted_at = datetime.now(UTC)
    for position, photo in enumerate((gone, first, second)):
        await make_entry_photo(db_session, entry=e, photo=photo, position=position)
    await db_session.commit()
    for path, user in ((FEED, member), (_on(diary), owner)):
        r = await client.get(path, headers=_auth(user))
        assert r.json() == {
            "kind": "years",
            "memories": [
                {
                    "id": str(e.id),
                    "diary_id": str(diary.id),
                    "diary_name": "Nora's Diary",
                    "entry_date": "2025-12-22",
                    "entry_end_date": None,
                    "title": "Test Entry",
                    "photo_id": str(first.id),
                    "years_ago": 1,
                }
            ],
        }


async def test_young_diary_gets_a_month_ago(client, db_session, family):
    owner, member, diary = family
    e = await _published(db_session, diary, date(2026, 11, 22), photo_of=owner)
    await _published(db_session, diary, date(2026, 11, 22))  # no photo
    await _published(db_session, diary, date(2026, 11, 21), photo_of=owner)
    for path, user in ((FEED, member), (_on(diary), owner)):
        # Sunday 22 November: the 21st had a photo in the same week.
        assert await _get(client, path, user) == NOTHING
    await db_session.execute(delete(Entry).where(Entry.entry_date == date(2026, 11, 21)))
    await db_session.commit()
    for path, user in ((FEED, member), (_on(diary), owner)):
        body = await _get(client, path, user)
        assert body["kind"] == "month"
        assert [(m["id"], m["years_ago"]) for m in body["memories"]] == [(str(e.id), 0)]


async def test_what_does_not_use_up_the_week(client, db_session, family, clock):
    owner, member, diary = family
    clock(2026, 12, 18, 12)  # a month before: Wednesday 18 November
    e = await _published(db_session, diary, date(2026, 11, 18), photo_of=owner)
    await _published(db_session, diary, date(2026, 11, 15), photo_of=owner)  # the week before
    await _published(db_session, diary, date(2026, 11, 16))  # no photo
    draft = await _published(db_session, diary, date(2026, 11, 16), photo_of=owner)
    draft.status = "draft"
    other = await make_diary(db_session, owner, name="Other", timezone="UTC")
    await _share(db_session, other, member)
    await _published(db_session, other, date(2026, 11, 16), photo_of=owner)
    await db_session.commit()
    assert await _ids(client, FEED, member) == [str(e.id)]


@pytest.mark.parametrize(
    ("day", "young"), [(date(2025, 12, 23), True), (date(2025, 12, 21), False)]
)
async def test_a_month_ago_ends_once_there_is_a_past(client, db_session, family, day, young):
    owner, member, diary = family
    await _published(db_session, diary, date(2026, 11, 22), photo_of=owner)
    await _published(db_session, diary, day)
    for path, user in ((FEED, member), (_on(diary), owner)):
        assert (len(await _ids(client, path, user)) == 1) is young


async def test_earlier_years_win_over_a_month_ago_in_the_feed(client, db_session, family):
    owner, member, young = family
    await _published(db_session, young, date(2026, 11, 22), photo_of=owner)
    old = await make_diary(db_session, owner, name="Old", timezone="UTC")
    await _share(db_session, old, member)
    e = await _published(db_session, old, date(2025, 12, 22))
    assert await _ids(client, FEED, member) == [str(e.id)]


@pytest.mark.parametrize("day", [date(2025, 12, 22), date(2026, 11, 22)])
async def test_query_count_does_not_grow(client, db_session, clock, day):
    import app.core.database as db_module

    counts = []
    for n in (1, 4):
        owner, member = await make_user(db_session), await make_user(db_session)
        for i in range(n):
            tz = ("UTC", "Asia/Tokyo", "America/New_York", "Europe/Paris")[i]
            d = await make_diary(db_session, owner, name=f"D{i}", timezone=tz)
            await _share(db_session, d, member)
            await _published(db_session, d, day, photo_of=owner)
        seen: list[str] = []

        def count(conn, cur, statement, *args, seen=seen):
            seen.append(statement)

        engine = db_module._engine.sync_engine
        event.listen(engine, "before_cursor_execute", count)
        try:
            body = await _get(client, FEED, member)
        finally:
            event.remove(engine, "before_cursor_execute", count)
        assert len(body["memories"]) == n
        counts.append(len(seen))
    assert counts[0] == counts[1]


async def test_an_entry_just_for_us_never_comes_back_by_itself(client, db_session, family):
    """Not for a viewer, who mustn't know of it, and not for those who may open it either."""
    owner, member, diary = family
    editor = await make_user(db_session, display_name="Uma")
    await _share(db_session, diary, editor, role="editor")
    await _published(db_session, diary, date(2025, 12, 22), photo_of=owner, status="just_us")
    for path, user in ((FEED, member), (FEED, editor), (_on(diary), owner), (_on(diary), member)):
        assert await _get(client, path, user) == NOTHING


async def test_an_entry_just_for_us_does_not_hold_back_a_month_ago(client, db_session, family):
    """A memory that stayed away without a reason would say that something is there."""
    owner, member, diary = family
    # A year old, and earlier in the same week: each would hold it back if it were published.
    await _published(db_session, diary, date(2025, 6, 1), photo_of=owner, status="just_us")
    await _published(db_session, diary, date(2026, 11, 17), photo_of=owner, status="just_us")
    clock_day = await _published(db_session, diary, date(2026, 11, 22), photo_of=owner)
    assert await _ids(client, FEED, member) == [str(clock_day.id)]
