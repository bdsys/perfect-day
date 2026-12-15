"""Nearest town from a photo's GPS, offline (tracker row 89)."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import func, select

from app.models import Place
from app.services.places import PlaceListError, iter_place_files, nearest_place, replace_place_list

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "geonames"


async def _load(db):
    return await replace_place_list(
        db, iter_place_files(FIXTURES), source_date=date(2026, 12, 15), min_rows=1
    )


async def test_nearby_town_in_the_us(db_session):
    assert await _load(db_session) == 8
    got = await nearest_place(db_session, 47.98, -122.20)
    assert got is not None
    assert got.label == "Everett, Washington"
    assert got.far is False
    assert got.distance_km < 2


async def test_nearby_town_elsewhere(db_session):
    await _load(db_session)
    got = await nearest_place(db_session, 48.86, 2.35)
    assert got is not None and got.label == "Paris, France" and got.far is False


async def test_far_out_at_sea_names_the_closest_town(db_session):
    await _load(db_session)
    got = await nearest_place(db_session, 47.5, -125.5)
    assert got is not None
    assert got.label.endswith(", Washington")
    assert got.far is True
    assert got.distance_km > 25


async def test_across_the_antimeridian(db_session):
    await _load(db_session)
    got = await nearest_place(db_session, -16.8, -179.99)
    assert got is not None and got.label == "Waiyevo, Fiji"


async def test_near_the_pole(db_session):
    await _load(db_session)
    got = await nearest_place(db_session, 89.9, 0.0)
    assert got is not None and got.far is True


async def test_empty_list_gives_nothing(db_session):
    assert await nearest_place(db_session, 47.98, -122.20) is None


async def test_a_short_list_is_refused_and_the_old_one_kept(db_session):
    await _load(db_session)
    with pytest.raises(PlaceListError):
        await replace_place_list(
            db_session, iter_place_files(FIXTURES), source_date=date(2026, 12, 16), min_rows=100
        )
    assert (await db_session.execute(select(func.count()).select_from(Place))).scalar_one() == 8


async def test_a_lookup_sends_nothing_out(db_session):
    await _load(db_session)

    def _refuse(*_a, **_k):
        raise AssertionError("a lookup must not use the network")

    with patch("httpx.AsyncClient.send", _refuse), patch("httpx.Client.send", _refuse):
        got = await nearest_place(db_session, 47.98, -122.20)
    assert got is not None
