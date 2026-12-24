"""Where an entry happened (PoC item 24).

First match wins: the parent's own choice, a photo's GPS, the location text
of the entry's calendar events, the diary's home place. A place the parent
set is never replaced by anything automatic.
Spec: docs/superpowers/specs/2026-11-12-per-entry-location-design.md
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Enrichment, Entry, EntryPhoto
from app.services.geocoding import place_from_event_text
from app.services.photo_order import photos_in_order
from app.services.places import nearest_place

_PRECISION = 6  # the columns are Numeric(9, 6)


def _rounded(lat, lon) -> tuple[float, float] | None:
    if lat is None or lon is None:
        return None
    return (round(float(lat), _PRECISION), round(float(lon), _PRECISION))


async def load_entry_for_location(db: AsyncSession, entry_id: uuid.UUID) -> Entry | None:
    """The entry with what its place is worked out from: photos, events, diary."""
    result = await db.execute(
        select(Entry)
        .where(Entry.id == entry_id)
        .options(
            selectinload(Entry.diary),
            selectinload(Entry.events),
            selectinload(Entry.entry_photos).selectinload(EntryPhoto.photo),
        )
    )
    return result.scalar_one_or_none()


def _photo_place(entry: Entry) -> tuple[float, float] | None:
    """The photo whose GPS says where the entry happened: the one that already does, while
    it is on the entry, else the first in order.

    Keeping the current one means that adding a photo taken earlier, or anything else that
    works the place out again, never moves an entry (and its weather) somewhere new.
    """
    places = [c for p in photos_in_order(entry) if (c := _rounded(p.lat, p.lon))]
    current = _rounded(entry.lat, entry.lon) if entry.location_source == "photo" else None
    if current in places:
        return current
    return places[0] if places else None


async def _choose_place(
    entry: Entry, db: AsyncSession
) -> tuple[str | None, tuple[float, float] | None, str | None, bool]:
    """(name, coordinates, source, far) for an entry without a parent-set place. Writes nothing.

    A photo's place is named from the offline town list on the NUC (row 89): its
    coordinates never leave the house. *far*: the nearest town is over 25 km away.
    """
    coords = _photo_place(entry)
    if coords is not None:
        town = await nearest_place(db, *coords)  # None until the town list is loaded
        if town is None:
            return None, coords, "photo", False
        return town.label, coords, "photo", town.far

    events = sorted(entry.events, key=lambda e: e.occurred_at or datetime.min.replace(tzinfo=UTC))
    for event in events:
        text = ((event.payload or {}).get("location") or "").strip()
        if not text:
            continue
        place = await place_from_event_text(text)
        if place is not None:
            return place.label, _rounded(place.lat, place.lon), "event", False

    if entry.diary is not None:
        home = _rounded(entry.diary.lat, entry.diary.lon)
        if home:
            return entry.diary.location_name, home, "home", False
    return None, None, None, False


async def resolve_entry_location(entry: Entry, db: AsyncSession) -> bool:
    """Work out *entry*'s place. Returns True if its coordinates changed.

    *entry* must have `diary`, `events` and `entry_photos.photo` loaded
    (see load_entry_for_location). The geocoding happens first, with no lock;
    the row is then re-read under a lock, so a place the parent saved in the
    meantime is kept, and only real changes are written.
    """
    if entry.location_source == "parent":
        return False
    name, coords, source, far = await _choose_place(entry, db)

    # FOR NO KEY UPDATE: does not wait on weather rows being inserted for this entry.
    await db.refresh(
        entry,
        attribute_names=["location_name", "lat", "lon", "location_source", "location_far"],
        with_for_update={"key_share": True},
    )
    if entry.location_source == "parent":
        return False
    before = _rounded(entry.lat, entry.lon)
    if coords != before:
        # Columns are Numeric: compare rounded values, or every run would rewrite them.
        entry.lat, entry.lon = coords if coords else (None, None)
    if entry.location_name != name:
        entry.location_name = name
    if entry.location_source != source:
        entry.location_source = source
    if entry.location_far != far:
        entry.location_far = far
    return coords != before


async def reset_weather(entry_id: uuid.UUID, db: AsyncSession) -> int:
    """Remove an entry's stored weather, so it is fetched again for a new place or dates."""
    result = await db.execute(
        delete(Enrichment).where(Enrichment.entry_id == entry_id, Enrichment.kind == "weather")
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


async def update_place_and_weather(
    entry_id: uuid.UUID, db: AsyncSession, *, refetch_weather: bool = False
) -> None:
    """Work out the entry's place, then make its weather match it.

    *refetch_weather*: the dates or a parent-set place changed, so stored
    weather is stale even if this run did not move the place.
    """
    from app.core.auth import deletion_state
    from app.models import User
    from app.workers.enrichments import enrich_entry_weather

    entry = await load_entry_for_location(db, entry_id)
    if entry is None or entry.deleted_at is not None:
        return
    # Rows 53/55 follow-up: working out the place sends the events' location text to
    # Open-Meteo's geocoder, and the weather sends the coordinates. Nothing goes out
    # for an account that is being deleted or blocked.
    owner = await db.get(User, entry.diary.owner_user_id) if entry.diary else None
    if owner is None or deletion_state(owner) != "active":
        return
    moved = await resolve_entry_location(entry, db)
    if moved or refetch_weather:
        await reset_weather(entry.id, db)
    coords = _rounded(entry.lat, entry.lon)
    # Commit before any weather call: the entry's row must not stay locked
    # while Open-Meteo answers (or times out).
    await db.commit()
    # Weather is kept only if the entry still has these coordinates when it is
    # stored: another job may have moved the place meanwhile.
    await enrich_entry_weather(entry_id, db, expected_coords=coords)
