"""Name a photo's place from an offline town list (tracker row 89).

The list is GeoNames `cities1000` ("all cities with a population > 1000 or seats of
adm div down to PPLA3", about 130,000 towns; CC BY 4.0, https://www.geonames.org/).
It lives in Postgres (`places`), so no process holds it in memory, and a lookup reads
only the database: a photo's coordinates never leave the NUC.

The lookup cuts the map into 0.1 degree squares (`cell`). It reads the photo's square
and the rings around it, widening until the nearest town found is closer than anything
outside the squares read, then answers with the great-circle distance worked out in SQL.

Files (https://download.geonames.org/export/dump/, format in its readme):
cities1000.txt (or cities1000.zip), admin1CodesASCII.txt, countryInfo.txt.
"""

from __future__ import annotations

import csv
import io
import math
import zipfile
import zlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy import bindparam, delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Place, PlaceListStatus

FAR_KM = 25.0
EARTH_KM = 6371.0088
KM_PER_DEGREE = 111.19  # one degree of latitude
_LAT_ROWS = 1800  # 0.1 degree rows from -90 to 90
_LON_COLS = 3600  # 0.1 degree columns around the world
_RINGS = (1, 2, 4, 8, 16, 32)
_BATCH = 5_000
_CITIES = "cities1000.txt"
_ADMIN1 = "admin1CodesASCII.txt"
_COUNTRIES = "countryInfo.txt"
# The real files have 51 US entries (states and DC) and about 250 countries. Fewer means
# a file that is not what it claims (an error page), which would mislabel every town and
# stick: names are not redone later (row 89 review).
MIN_US_STATES = 50
MIN_COUNTRIES = 200
# Damage the zip and text readers can raise beyond OSError (row 89 review).
_BROKEN = (OSError, UnicodeDecodeError, zlib.error, EOFError, csv.Error)


class PlaceListError(Exception):
    """The town list's files are missing, do not parse, or are too short to trust."""


@dataclass(frozen=True)
class PlaceRow:
    geonameid: int
    name: str
    lat: float
    lon: float
    region: str
    country_code: str
    population: int


@dataclass(frozen=True)
class NearestPlace:
    label: str
    distance_km: float
    far: bool


def _row_col(lat: float, lon: float) -> tuple[int, int]:
    row = min(max(math.floor(lat * 10), -900), 899)
    col = (math.floor(lon * 10) + 1800) % _LON_COLS
    return row, col


def cell_of(lat: float, lon: float) -> int:
    """The 0.1 degree map square a point falls in; columns wrap at the antimeridian."""
    row, col = _row_col(lat, lon)
    return (row + 900) * _LON_COLS + col


# --------------------------------------------------------------------------- files


def _read_text(directory: Path, name: str) -> str:
    try:
        return (directory / name).read_text(encoding="utf-8")
    except _BROKEN as exc:
        raise PlaceListError(f"{name}: {exc}") from exc


def _cities_lines(directory: Path) -> Iterator[str]:
    zipped = directory / "cities1000.zip"
    try:
        if zipped.exists():
            with zipfile.ZipFile(zipped) as z, z.open(_CITIES) as raw:
                yield from io.TextIOWrapper(raw, encoding="utf-8")
            return
        with open(directory / _CITIES, encoding="utf-8") as f:
            yield from f
    except (*_BROKEN, KeyError, zipfile.BadZipFile) as exc:
        raise PlaceListError(f"{_CITIES}: {exc}") from exc


def iter_place_files(directory: Path) -> Iterator[PlaceRow]:
    """Stream the towns from the GeoNames files in *directory*."""
    states: dict[str, str] = {}
    for line in _read_text(directory, _ADMIN1).splitlines():
        cols = line.split("\t")
        if len(cols) >= 2 and cols[0].startswith("US."):
            states[cols[0][3:]] = cols[1]
    countries: dict[str, str] = {}
    for line in _read_text(directory, _COUNTRIES).splitlines():
        if not line or line.startswith("#"):
            continue
        cols = line.split("\t")
        if len(cols) >= 5:
            countries[cols[0]] = cols[4]
    if len(states) < MIN_US_STATES:
        raise PlaceListError(f"{_ADMIN1}: only {len(states)} US states")
    if len(countries) < MIN_COUNTRIES:
        raise PlaceListError(f"{_COUNTRIES}: only {len(countries)} countries")

    for n, line in enumerate(_cities_lines(directory), start=1):
        if not line.strip():
            continue
        try:
            cols = next(csv.reader([line.rstrip("\n")], delimiter="\t", quoting=csv.QUOTE_NONE))
        except csv.Error as exc:
            raise PlaceListError(f"{_CITIES} line {n} does not parse") from exc
        try:
            geonameid, name = int(cols[0]), cols[1]
            lat, lon = float(cols[4]), float(cols[5])
            cc, admin1 = cols[8], cols[10]
            population = int(cols[14] or 0)
        except (IndexError, ValueError) as exc:
            raise PlaceListError(f"{_CITIES} line {n} does not parse") from exc
        if not name or not -90 <= lat <= 90 or not -180 <= lon <= 180:
            raise PlaceListError(f"{_CITIES} line {n} does not parse")
        region = states.get(admin1, cc) if cc == "US" else countries.get(cc, cc)
        yield PlaceRow(geonameid, name, lat, lon, region, cc, population)


# --------------------------------------------------------------------------- load


async def replace_place_list(
    db: AsyncSession, rows: Iterable[PlaceRow], *, source_date: date, min_rows: int = 100_000
) -> int:
    """Replace the whole list in one transaction; refuse a list shorter than *min_rows*.

    Rows are inserted in batches while they are read, so the list is never all in memory.
    On any error the transaction is rolled back and the old list stays.
    """
    count = 0
    try:
        await db.execute(delete(Place))
        batch: list[dict] = []
        for r in rows:
            batch.append(
                {
                    "geonameid": r.geonameid, "name": r.name, "lat": r.lat, "lon": r.lon,
                    "region": r.region, "country_code": r.country_code,
                    "population": r.population, "cell": cell_of(r.lat, r.lon),
                }
            )  # fmt: skip
            if len(batch) >= _BATCH:
                await db.execute(insert(Place), batch)
                count += len(batch)
                batch = []
        if batch:
            await db.execute(insert(Place), batch)
            count += len(batch)
        if count < min_rows:
            raise PlaceListError(f"only {count} towns, expected at least {min_rows}")
        now = datetime.now(tz=UTC)
        values = {"source_date": source_date, "loaded_at": now, "row_count": count,
                  "last_error": None, "last_error_at": None}  # fmt: skip
        await db.execute(
            insert(PlaceListStatus)
            .values(id=1, **values)
            .on_conflict_do_update(index_elements=["id"], set_=values)
        )
        await db.commit()
    except BaseException:
        await db.rollback()
        raise
    return count


# --------------------------------------------------------------------------- lookup


def _distance_sql():
    """Great-circle distance in km from (:lat, :lon) to a places row (haversine)."""
    lat1, lon1 = func.radians(bindparam("lat")), func.radians(bindparam("lon"))
    lat2, lon2 = func.radians(Place.lat), func.radians(Place.lon)
    a = func.power(func.sin((lat2 - lat1) / 2), 2) + func.cos(lat1) * func.cos(lat2) * func.power(
        func.sin((lon2 - lon1) / 2), 2
    )
    return 2 * EARTH_KM * func.asin(func.least(1.0, func.sqrt(a)))


def _ring_cells(lat: float, lon: float, k: int) -> list[int]:
    row, col = _row_col(lat, lon)
    cells = []
    for dr in range(-k, k + 1):
        r = row + dr
        if r < -900 or r > 899:
            continue
        for dc in range(-k, k + 1):
            cells.append((r + 900) * _LON_COLS + (col + dc) % _LON_COLS)
    return cells


def _covered_km(lat: float, k: int) -> float:
    """Every point within this distance of the photo lies inside the squares read."""
    widest = math.radians(min(89.9, abs(lat) + k * 0.1))
    return k * 0.1 * KM_PER_DEGREE * math.cos(widest)


def _label(name: str, region: str) -> str:
    return f"{name}, {region}" if region and region != name else name


async def nearest_place(db: AsyncSession, lat: float, lon: float) -> NearestPlace | None:
    """The nearest town to a point, from the database only; None if no list is loaded."""
    dist = _distance_sql().label("km")
    base = select(Place.name, Place.region, dist).order_by(dist, Place.population.desc()).limit(1)
    params = {"lat": lat, "lon": lon}
    for k in _RINGS:
        q = base.where(Place.cell.in_(bindparam("cells", expanding=True)))
        best = (await db.execute(q, {**params, "cells": _ring_cells(lat, lon, k)})).first()
        if best is not None and best.km <= _covered_km(lat, k):
            return NearestPlace(_label(best.name, best.region), float(best.km), best.km > FAR_KM)
    best = (await db.execute(base, params)).first()  # far out at sea or near a pole
    if best is None:
        return None
    return NearestPlace(_label(best.name, best.region), float(best.km), best.km > FAR_KM)


__all__ = [
    "FAR_KM", "NearestPlace", "PlaceListError", "PlaceRow", "cell_of", "iter_place_files",
    "nearest_place", "replace_place_list",
]  # fmt: skip
