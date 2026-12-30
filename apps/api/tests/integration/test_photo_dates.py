"""The Photos page, step two (row 156): which photos are loose, what they are on, and their dates.

Design: docs/superpowers/specs/2026-12-30-photo-manager-step-2-design.md.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.models import DiaryPermission, Entry, EntryTag, Photo
from tests.fixtures.factories import make_entry, make_entry_photo
from tests.integration.talk_helpers import auth
from tests.integration.test_photo_library import (  # noqa: F401  # fixtures
    _library,
    _photos,
    _post,
    _set_status,
    f,
    refreshed,
)

LA = "America/Los_Angeles"


async def _date(client, who, photos, day: str, time: str | None = None, zone: str | None = LA):
    return await client.post(
        "/v1/photos/date",
        json={
            "photo_ids": [str(p.id) for p in photos],
            "day": day,
            "time": time,
            "time_zone": zone,
        },
        headers=auth(who),
    )


async def _own(client, who, photos):
    return await _post(client, who, "own-date", photos)


async def _taken(client, who, photo) -> datetime | None:
    at = (await _library(client, who))[str(photo.id)]["taken_at"]
    return datetime.fromisoformat(at) if at else None


# --- What a photo is on -------------------------------------------------------------------


async def test_the_library_says_which_photos_are_on_no_entry(client, db_session, f):  # noqa: F811
    entry = await make_entry(db_session, f.diary, status="published")
    trash = await make_entry(db_session, f.diary, status="published")
    (on,), (loose,), (binned,) = [
        await _photos(db_session, f.owner, 1, e) for e in (entry, None, trash)
    ]
    trash.deleted_at = datetime.now(UTC)
    await db_session.commit()
    seen = await _library(client, f.owner)
    assert [seen[str(p.id)]["loose"] for p in (on, loose, binned)] == [False, True, True]


@pytest.mark.parametrize("hidden", ["just_us", "left"])
async def test_a_photo_on_an_entry_they_cannot_open_is_not_loose(client, db_session, f, hidden):  # noqa: F811
    """Tidying up would take it out of somebody else's diary."""
    entry = await make_entry(db_session, f.diary, status="published")
    (photo,) = await _photos(db_session, f.mary, 1, entry)
    if hidden == "just_us":
        await _set_status(db_session, entry, "just_us")
    else:
        await db_session.execute(
            DiaryPermission.__table__.delete().where(DiaryPermission.user_id == f.mary.id)
        )
        await db_session.commit()
    seen = (await _library(client, f.mary))[str(photo.id)]
    assert (seen["loose"], seen["entries"]) == (False, 0)
    r = await client.get(f"/v1/photos/{photo.id}/entries", headers=auth(f.mary))
    assert (r.status_code, r.json()) == (200, [])  # and nothing says that there is one


async def test_the_entries_a_photo_is_on_newest_first(client, db_session, f):  # noqa: F811
    old = await make_entry(db_session, f.diary, status="published")
    new = await make_entry(db_session, f.diary, status="published")
    await db_session.execute(
        update(Entry).where(Entry.id == old.id).values(entry_date=date(2020, 1, 1), title="Snow")
    )
    await db_session.execute(
        update(Entry).where(Entry.id == new.id).values(entry_date=date(2026, 1, 1), title="Zoo")
    )
    (photo,) = await _photos(db_session, f.owner, 1, old)
    await make_entry_photo(db_session, entry=new, photo=photo)
    await db_session.commit()
    r = await client.get(f"/v1/photos/{photo.id}/entries", headers=auth(f.owner))
    assert r.status_code == 200, r.text
    assert [(e["title"], e["entry_date"], e["diary_name"]) for e in r.json()] == [
        ("Zoo", "2026-01-01", f.diary.name),
        ("Snow", "2020-01-01", f.diary.name),
    ]
    r = await client.get(f"/v1/photos/{photo.id}/entries", headers=auth(f.uma))
    assert r.status_code == 404  # she can open the entry, but it isn't her photo


async def test_a_friend_who_is_only_tagged_is_not_told_whose_diary(client, db_session, f):  # noqa: F811
    entry = await make_entry(db_session, f.diary, status="published")
    (photo,) = await _photos(db_session, f.mary, 1, entry)

    async def names() -> list[str | None]:
        r = await client.get(f"/v1/photos/{photo.id}/entries", headers=auth(f.mary))
        return [e["diary_name"] for e in r.json()]

    assert await names() == [f.diary.name]
    await db_session.execute(
        DiaryPermission.__table__.delete().where(DiaryPermission.user_id == f.mary.id)
    )
    db_session.add(EntryTag(entry_id=entry.id, user_id=f.mary.id))
    await db_session.commit()
    assert await names() == [None]


# --- Changing the date --------------------------------------------------------------------


async def test_a_day_for_several_keeps_each_ones_time(client, db_session, f):  # noqa: F811
    # 20:30:05 on December 3 in Los Angeles, which is the 4th in UTC.
    (evening,) = await _photos(
        db_session, f.owner, taken_at=datetime(2010, 12, 4, 4, 30, 5, tzinfo=UTC)
    )
    (undated,) = await _photos(db_session, f.owner)
    r = await _date(client, f.owner, [evening, undated], "2012-07-01")
    assert r.status_code == 204, r.text
    # Summer time there on the new day.
    assert await _taken(client, f.owner, evening) == datetime(2012, 7, 2, 3, 30, 5, tzinfo=UTC)
    assert await _taken(client, f.owner, undated) == datetime(2012, 7, 1, 19, 0, tzinfo=UTC)


async def test_a_day_and_a_time(client, db_session, f):  # noqa: F811
    (photo,) = await _photos(db_session, f.owner)
    assert (await _date(client, f.owner, [photo], "2012-07-01", "08:15")).status_code == 204
    assert await _taken(client, f.owner, photo) == datetime(2012, 7, 1, 15, 15, tzinfo=UTC)


async def test_a_zone_nobody_knows_is_no_reason_to_fail(client, db_session, f):  # noqa: F811
    (photo,) = await _photos(db_session, f.owner)
    assert (
        await _date(client, f.owner, [photo], "2012-07-01", None, "Mars/Base")
    ).status_code == 204
    assert await _taken(client, f.owner, photo) == datetime(2012, 7, 1, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize("own", [datetime(2010, 6, 1, 18, 0, tzinfo=UTC), None])
async def test_the_photos_own_date_comes_back(client, db_session, f, own):  # noqa: F811
    (photo,) = await _photos(db_session, f.owner, taken_at=own)
    for day in ("2012-07-01", "2013-07-01"):  # twice: the first change isn't its own date
        assert (await _date(client, f.owner, [photo], day)).status_code == 204
    seen = (await _library(client, f.owner))[str(photo.id)]
    assert seen["date_changed"] is True
    assert (seen["own_taken_at"] and datetime.fromisoformat(seen["own_taken_at"])) == own
    assert (await _own(client, f.owner, [photo])).status_code == 204
    assert (await _own(client, f.owner, [photo])).status_code == 204  # again: nothing to undo
    seen = (await _library(client, f.owner))[str(photo.id)]
    assert (seen["date_changed"], seen["own_taken_at"]) == (False, None)
    assert await _taken(client, f.owner, photo) == own


@pytest.mark.parametrize("change", [lambda c, w, p: _date(c, w, p, "2012-07-01"), _own])
async def test_all_or_none_change(client, db_session, f, change):  # noqa: F811
    at = datetime(2010, 6, 1, 18, 0, tzinfo=UTC)
    (mine,) = await _photos(db_session, f.owner, taken_at=at)
    (theirs,) = await _photos(db_session, f.mary, taken_at=at)
    assert (await change(client, f.owner, [mine, theirs])).status_code == 404
    assert await _taken(client, f.owner, mine) == at == await _taken(client, f.mary, theirs)
    (gone,) = await _photos(db_session, f.owner)
    await _post(client, f.owner, "delete", [gone])
    assert (await change(client, f.owner, [mine, gone])).status_code == 404


async def test_which_days_there_are(client, db_session, f):  # noqa: F811
    (photo,) = await _photos(db_session, f.owner)
    # Kiritimati is the first place on earth where it is a new day.
    today = datetime.now(UTC) + timedelta(hours=14)
    ok, late = ((today + timedelta(days=n)).date().isoformat() for n in (1, 2))
    for day, code in (("1825-12-31", 422), (late, 422), ("1826-01-01", 204), (ok, 204)):
        r = await _date(client, f.owner, [photo], day, None, "Pacific/Kiritimati")
        assert r.status_code == code, (day, r.text)
        if code == 422:
            assert r.json()["detail"]["code"] == "bad_day"


async def test_it_moves_among_the_photos_of_its_entry(client, db_session, f, refreshed):  # noqa: F811
    entry = await make_entry(db_session, f.diary, status="published")
    (first,) = await _photos(
        db_session, f.owner, 1, entry, taken_at=datetime(2026, 1, 1, 10, tzinfo=UTC)
    )
    (second,) = await _photos(
        db_session, f.owner, 1, entry, taken_at=datetime(2026, 1, 1, 11, tzinfo=UTC)
    )
    before = await db_session.scalar(select(Entry.entry_date))

    async def order() -> list[uuid.UUID]:
        r = await client.get(f"/v1/entries/{entry.id}", headers=auth(f.mary))
        return [uuid.UUID(p["id"]) for p in r.json()["photos"]]

    assert await order() == [first.id, second.id]
    assert (await _date(client, f.owner, [second], "2025-12-31")).status_code == 204
    assert await order() == [second.id, first.id]
    assert refreshed == []  # an entry keeps its place, whatever the order (_photo_place)
    assert (await _own(client, f.owner, [second])).status_code == 204
    assert await order() == [first.id, second.id]
    assert await db_session.scalar(select(Entry.entry_date)) == before


async def test_a_photo_nobody_touched_has_its_own_date(client, db_session, f):  # noqa: F811
    (photo,) = await _photos(db_session, f.owner)
    row = await db_session.get(Photo, photo.id)
    assert (row.date_changed, row.own_taken_at) == (False, None)
