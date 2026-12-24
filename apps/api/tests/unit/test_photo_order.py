"""The order an entry's photos are listed in (no database)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from itertools import permutations

import pytest

from app.models import Diary, Entry, EntryPhoto, Photo
from app.routers.v1.entries import _entry_out_from_orm
from app.services import entry_location

DAY = datetime(2026, 5, 16, tzinfo=UTC)


def _link(hour=None, *, position=None, uploaded=0, at=(None, None), deleted=False) -> EntryPhoto:
    photo = Photo(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        s3_key="k",
        source="upload",
        taken_at=None if hour is None else DAY + timedelta(hours=hour),
        created_at=DAY + timedelta(days=1, minutes=uploaded),
        lat=at[0],
        lon=at[1],
        deleted_at=DAY if deleted else None,
    )
    return EntryPhoto(photo=photo, photo_id=photo.id, position=position)


def _entry(links: list[EntryPhoto], **fields) -> Entry:
    return Entry(
        id=uuid.uuid4(),
        diary_id=uuid.uuid4(),
        entry_date=date(2026, 5, 16),
        status="published",
        created_by="manual",
        creation_source="manual",
        body_source="user",
        created_at=DAY,
        updated_at=DAY,
        location_far=False,
        entry_photos=links,
        diary=Diary(name="Diary"),
        **fields,
    )


def test_position_then_time_taken_then_upload_order():
    links = [
        _link(23, position=0),
        _link(8),
        _link(12),
        _link(19, uploaded=1),
        _link(19, uploaded=2),
        _link(None, uploaded=1),
        _link(None, uploaded=2),
    ]
    want = [x.photo.id for x in links]
    stored = [links[i] for i in (4, 6, 2, 0, 5, 3, 1)] + [_link(1, deleted=True)]
    for given in (stored, stored[::-1]):
        entry = _entry(given)
        out = _entry_out_from_orm(entry, entry.diary, can_edit=True, exact_places=True)
        assert [p.id for p in out.photos] == want


SEATTLE, EVERETT = (47.606209, -122.332069), (47.978985, -122.202079)


@pytest.mark.parametrize(
    ("source", "current", "expected"),
    [
        (None, None, EVERETT),  # a new place: the first photo taken
        ("photo", SEATTLE, SEATTLE),  # stays while its photo is on the entry
        ("home", SEATTLE, EVERETT),  # only a photo's place is kept
        ("photo", (1.0, 2.0), EVERETT),  # that photo is gone
    ],
)
async def test_which_photo_names_the_place(monkeypatch, source, current, expected):
    async def no_town(db, lat, lon):
        return None

    monkeypatch.setattr(entry_location, "nearest_place", no_town)
    lat, lon = current or (None, None)
    links = [_link(9, at=EVERETT), _link(15, at=SEATTLE), _link(12)]
    for given in permutations(links):
        entry = _entry(list(given), location_source=source, lat=lat, lon=lon)
        _, coords, chosen, _ = await entry_location._choose_place(entry, None)
        assert (coords, chosen) == (expected, "photo")
