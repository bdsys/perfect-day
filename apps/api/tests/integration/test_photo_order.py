"""Photos on an entry come in one order everywhere: position if set, then when each was
taken, then when it was uploaded."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.core.security import create_access_token
from app.models import DiaryPermission, PhotoShare, PhotoShareItem, ReceivedPhoto
from app.services.entry_location import load_entry_for_location, resolve_entry_location
from tests.fixtures.factories import (
    make_diary,
    make_entry,
    make_entry_photo,
    make_photo,
    make_user,
)

DAY = datetime(2026, 5, 16, tzinfo=UTC)
SEATTLE = (47.606209, -122.332069)
EVERETT = (47.978985, -122.202079)
TACOMA = (47.252877, -122.444291)


def _auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(str(user.id))}"}


@pytest.fixture
async def family(client, db_session):
    owner = await make_user(db_session, display_name="Sam", subscription_tier="family")
    member = await make_user(db_session, display_name="Mary")
    diary = await make_diary(db_session, owner, name="Nora's Diary")
    db_session.add(DiaryPermission(diary_id=diary.id, user_id=member.id, role="viewer"))
    entry = await make_entry(db_session, diary, status="published")
    entry.published_at = datetime.now(UTC) - timedelta(hours=1)
    await db_session.commit()
    return owner, member, diary, entry


async def _attach(db, owner, entry, *, hour=None, position=None, uploaded=None, at=None):
    taken = None if hour is None else DAY + timedelta(hours=hour)
    lat, lon = at or (None, None)
    photo = await make_photo(db, user=owner, taken_at=taken, lat=lat, lon=lon)
    if uploaded is not None:
        photo.created_at = DAY + timedelta(days=1, minutes=uploaded)
    await make_entry_photo(db, entry=entry, photo=photo, position=position)
    await db.commit()
    return photo


async def test_entry_and_feed_show_photos_in_the_order_they_were_taken(
    client, db_session, family
):
    owner, member, _, entry = family
    evening = await _attach(db_session, owner, entry, hour=19)
    undated_second = await _attach(db_session, owner, entry, uploaded=2)
    morning = await _attach(db_session, owner, entry, hour=8)
    undated_first = await _attach(db_session, owner, entry, uploaded=1)
    noon = await _attach(db_session, owner, entry, hour=12)
    placed = await _attach(db_session, owner, entry, hour=23, position=0)
    want = [str(p.id) for p in (placed, morning, noon, evening, undated_first, undated_second)]

    for who in (owner, member):
        page = (await client.get(f"/v1/entries/{entry.id}", headers=_auth(who))).json()
        assert [p["id"] for p in page["photos"]] == want
    feed = (await client.get("/v1/feed", headers=_auth(member))).json()
    assert feed["entries"][0]["photo_ids"] == want


async def test_photos_taken_in_the_same_second_keep_upload_order(client, db_session, family):
    owner, _, _, entry = family
    made = {n: await _attach(db_session, owner, entry, hour=9, uploaded=n) for n in (3, 1, 4, 2)}
    page = (await client.get(f"/v1/entries/{entry.id}", headers=_auth(owner))).json()
    assert [p["id"] for p in page["photos"]] == [str(made[n].id) for n in (1, 2, 3, 4)]


async def test_a_deleted_photo_is_left_out(client, db_session, family):
    owner, _, _, entry = family
    kept = await _attach(db_session, owner, entry, hour=9)
    gone = await _attach(db_session, owner, entry, hour=8)
    gone.deleted_at = datetime.now(UTC)
    await db_session.commit()
    page = (await client.get(f"/v1/entries/{entry.id}", headers=_auth(owner))).json()
    assert [p["id"] for p in page["photos"]] == [str(kept.id)]


# ---------------------------------------------------------------------------
# The entry's place
# ---------------------------------------------------------------------------


async def _resolve(db_session, entry):
    db_session.expunge_all()  # as a worker sees it: nothing already loaded
    loaded = await load_entry_for_location(db_session, entry.id)
    assert loaded is not None
    moved = await resolve_entry_location(loaded, db_session)
    await db_session.commit()
    where = None if loaded.lat is None else (float(loaded.lat), float(loaded.lon))
    return moved, where


async def test_a_new_place_comes_from_the_first_photo_taken(client, db_session, family):
    owner, _, _, entry = family
    await _attach(db_session, owner, entry, hour=15, at=SEATTLE)
    await _attach(db_session, owner, entry, hour=9, at=EVERETT)
    assert await _resolve(db_session, entry) == (True, EVERETT)


async def test_a_photo_place_stays_while_its_photo_is_on_the_entry(client, db_session, family):
    """Entries from before photos had an order must not move when they are next touched."""
    owner, _, _, entry = family
    first_attached = await _attach(db_session, owner, entry, hour=15, at=SEATTLE)
    assert await _resolve(db_session, entry) == (True, SEATTLE)
    await _attach(db_session, owner, entry, hour=9, at=EVERETT)
    await _attach(db_session, owner, entry, hour=8, at=TACOMA)
    assert await _resolve(db_session, entry) == (False, SEATTLE)

    # Once that photo is gone, the earliest of the rest names the place.
    (await db_session.merge(first_attached)).deleted_at = datetime.now(UTC)
    await db_session.commit()
    assert await _resolve(db_session, entry) == (True, TACOMA)


async def test_a_photo_beats_a_place_that_came_from_home(client, db_session, family):
    owner, _, diary, entry = family
    diary.lat, diary.lon = EVERETT
    await db_session.commit()
    assert await _resolve(db_session, entry) == (True, EVERETT)
    assert (await load_entry_for_location(db_session, entry.id)).location_source == "home"
    # Same spot as home, but a later photo: the kept place is only ever a photo's.
    await _attach(db_session, owner, entry, hour=15, at=EVERETT)
    await _attach(db_session, owner, entry, hour=9, at=SEATTLE)
    assert await _resolve(db_session, entry) == (True, SEATTLE)


async def test_weather_never_uses_a_deleted_photo(client, db_session, family, monkeypatch):
    from app.workers import open_meteo
    from app.workers.enrichments import enrich_entry_weather

    asked = []

    async def fetch(lat, lon, day):
        asked.append((lat, lon))

    monkeypatch.setattr(open_meteo, "fetch_daily", fetch)
    owner, _, _, entry = family
    gone = await _attach(db_session, owner, entry, hour=8, at=SEATTLE)
    gone.deleted_at = datetime.now(UTC)
    await db_session.commit()
    await enrich_entry_weather(entry.id, db_session)
    assert asked == []


# ---------------------------------------------------------------------------
# Photos sent to someone
# ---------------------------------------------------------------------------


async def test_the_box_keeps_the_order_the_photos_were_sent_in(client, db_session, family):
    owner, member, diary, entry = family
    photos = [await _attach(db_session, owner, entry, hour=h) for h in range(8, 14)]
    share = PhotoShare(
        diary_id=diary.id,
        entry_id=entry.id,
        created_by_user_id=owner.id,
        expires_at=datetime.now(UTC) + timedelta(days=7),
    )
    db_session.add(share)
    await db_session.flush()
    received = {}
    for i, p in enumerate(photos):
        db_session.add(PhotoShareItem(share_id=share.id, position=i, photo_id=p.id))
        received[i] = ReceivedPhoto(
            user_id=member.id,
            share_id=share.id,
            source_photo_id=p.id,
            from_name="Sam",
            status="processing",
        )
    db_session.add_all(received.values())  # one transaction: they share received_at
    await db_session.commit()
    r = await client.get("/v1/received-photos", headers=_auth(member))
    assert r.status_code == 200, r.text
    assert [x["id"] for x in r.json()] == [str(received[i].id) for i in range(6)]
