"""An entry as someone with view-only access gets it (Andrew, 2026-12-22).

An allow list: a field that isn't named in this file never leaves the API for a viewer, so a
field added to `EntryOut` is hidden from them until someone adds it here on purpose.
`tests/unit/test_viewer_entry.py` fails until that choice is made for a new field.

Viewers read the entry, not what it was made from: no calendar events, rules, AI details,
word warnings or plan numbers, no exact places, and not when a photo was taken (an entry's
photos come in that order already, `photo_order.py`). An editor whose owner's plan doesn't
allow editors is a viewer (`effective_role`).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import BaseModel, BeforeValidator

from app.services.talk import TalkCounts

if TYPE_CHECKING:
    from app.routers.v1.entries import EntryOut


class ViewerPhotoOut(BaseModel):
    id: uuid.UUID
    mime_type: str | None
    bytes: int | None
    source: str
    finalized_at: datetime | None
    created_at: datetime
    deleted_at: datetime | None
    has_thumbnail: bool


class ViewerWeather(BaseModel):
    """What `workers/open_meteo.py` stores for a day."""

    date: str | None = None
    temperature_max_c: float | None = None
    temperature_min_c: float | None = None
    precipitation_mm: float | None = None
    weathercode: int | None = None
    condition: str | None = None
    sunrise: str | None = None
    sunset: str | None = None


class ViewerEnrichmentOut(BaseModel):
    id: uuid.UUID
    kind: Literal["weather"]
    source: str | None
    payload: ViewerWeather
    captured_for_at: datetime | None
    fetched_at: datetime


def _shown_place_source(source: str) -> str | None:
    """The page credits GeoNames for a photo's town and calls an unnamed home "Home". That
    a calendar event gave the place is about the event, so it isn't said."""
    return source if source in ("photo", "home") else None


class ViewerLocationOut(BaseModel):
    name: str | None
    source: Annotated[Literal["photo", "home"] | None, BeforeValidator(_shown_place_source)]
    far: bool


class ViewerEntryOut(BaseModel):
    id: uuid.UUID
    diary_id: uuid.UUID
    entry_date: date
    entry_end_date: date | None
    child_age: str | None
    title: str | None
    body_markdown: str | None
    status: str
    published_at: datetime | None
    deleted_at: datetime | None
    created_at: datetime
    updated_at: datetime
    photos: list[ViewerPhotoOut]
    enrichments: list[ViewerEnrichmentOut]
    location: ViewerLocationOut | None
    tz_override: str | None
    can_edit: Literal[False]
    temperature_unit: Literal["F", "C"] | None
    talk: TalkCounts | None


def viewer_entry(entry: EntryOut) -> ViewerEntryOut:
    """*entry* with only what a viewer may have."""
    weather = [e for e in entry.enrichments if e.kind == "weather"]
    return ViewerEntryOut.model_validate(
        entry.model_copy(update={"enrichments": weather}), from_attributes=True
    )
