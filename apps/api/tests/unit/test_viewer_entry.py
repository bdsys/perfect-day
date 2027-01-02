"""A new field on an entry is a choice: is it for people with view-only access too?

They get only what services/viewer_entry.py names (Andrew, 2026-12-22), so a new field is
hidden from them until it is added there. These tests fail until it is on one of the lists.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import pytest
from pydantic import BaseModel, TypeAdapter

from app.routers.v1.entries import EnrichmentOut, EntryOut, EventOut, LocationOut
from app.routers.v1.find_entries import FoundEntry, SearchHit
from app.routers.v1.photos import PhotoOut
from app.services.talk import TalkCounts
from app.services.viewer_entry import (
    ViewerEnrichmentOut,
    ViewerEntryOut,
    ViewerLocationOut,
    ViewerPhotoOut,
    ViewerWeather,
    viewer_entry,
)
from app.workers.open_meteo import _normalize

# Owner and editors only. Adding a field here is saying: viewers don't get this.
NOT_FOR_VIEWERS = {
    EntryOut: {
        # The calendar events, and what says the entry came from one.
        "events", "rule_matches", "creation_source", "created_by",
        # The AI's part: an entry reads as the owner's own.
        "body_source", "flagged_tokens", "last_generation", "suggestion", "ai_status", "self_share",
        "plan",
        # What a draft on screen says, for those who may publish it.
        "review_version",
        # Who is tagged and not in the diary, for whoever decides who sees it.
        "guests",
        # The trash is the owner's.
        "erases_at",
    },
    # When it was taken, too: the photos come in order, so nothing has to say it. Nor what file
    # it was, where it came from and when it was uploaded: pages ask for a picture by its id.
    PhotoOut: {
        "lat", "lon", "taken_at", "mime_type", "bytes", "source", "finalized_at", "created_at",
        "deleted_at", "has_thumbnail",
    },
    LocationOut: {"lat", "lon"},
    EnrichmentOut: set(),
}  # fmt: skip


@pytest.mark.parametrize(
    ("full", "viewers"),
    [
        (EntryOut, ViewerEntryOut),
        (PhotoOut, ViewerPhotoOut),
        (LocationOut, ViewerLocationOut),
        (EnrichmentOut, ViewerEnrichmentOut),
    ],
)
def test_every_field_is_either_for_viewers_or_not(full: type[BaseModel], viewers: type[BaseModel]):
    fields, shown, hidden = set(full.model_fields), set(viewers.model_fields), NOT_FOR_VIEWERS[full]
    assert shown & hidden == set()
    assert fields == shown | hidden, (
        f"Decide whether viewers get this field of {full.__name__}: add it to "
        f"{viewers.__name__} in services/viewer_entry.py, or to NOT_FOR_VIEWERS here."
    )


def test_what_is_stored_about_the_weather_was_decided_too():
    day = date(2026, 5, 16)
    stored = _normalize({"daily": {"time": [day.isoformat()], "weathercode": [3]}}, day)
    assert stored is not None
    assert set(stored) == set(ViewerWeather.model_fields)


def test_an_entry_found_by_month_or_search_says_only_this():
    """Everyone in the diary gets these two, viewers too."""
    found = {"id", "title", "entry_date", "entry_end_date", "status"}
    assert set(FoundEntry.model_fields) == found
    assert set(SearchHit.model_fields) == found | {"snippet"}


def test_counts_a_viewer_gets_are_only_these():
    assert set(TalkCounts.model_fields) == {"reactions", "comments"}


def _entry() -> EntryOut:
    now = datetime(2026, 5, 16, 16, 7, tzinfo=UTC)
    some_id = uuid.uuid4()
    return EntryOut(
        id=some_id, diary_id=some_id, entry_date=now.date(), entry_end_date=None, title="T",
        body_markdown="B", flagged_tokens=["Kettle"], status="published", created_by="auto",
        published_at=now, deleted_at=None, created_at=now, updated_at=now,
        events=[EventOut(
            id=some_id, source="google_calendar", occurred_at=now, summary="Zorbing",
            description="", location="", start={}, end={}, attendees=[], status="",
        )],
        location=LocationOut(name="Everett", lat=47.5, lon=-122.5, source="event"),
        enrichments=[
            EnrichmentOut(
                id=some_id, kind=kind, source="x", payload=payload, captured_for_at=now,
                fetched_at=now,
            )
            for kind, payload in (("weather", {"weathercode": 3}), ("music", {"song": "Zorba"}))
        ],
    )  # fmt: skip


def test_a_viewer_gets_the_short_form_through_the_endpoints_own_response_model():
    """The endpoints answer with either shape: the right one must come out."""
    either = TypeAdapter(EntryOut | ViewerEntryOut)
    full = _entry()

    sent = either.dump_json(either.validate_python(viewer_entry(full))).decode()
    kept = either.dump_json(either.validate_python(full)).decode()

    for text in ("Zorb", "Kettle", "events", '"auto"', "47.5", '"event"', "music"):
        assert text not in sent
    assert '"weathercode":3' in sent
    assert '"name":"Everett"' in sent
    assert "Zorbing" in kept
    assert "Kettle" in kept
    assert "47.5" in kept


@pytest.mark.parametrize(
    ("stored", "said"), [("photo", "photo"), ("home", "home"), ("event", None), ("parent", None)]
)
def test_only_places_the_page_labels_keep_their_source(stored: str, said: str | None):
    entry = _entry()
    entry.location = LocationOut(name=None, lat=1.0, lon=1.0, source=stored)
    location = viewer_entry(entry).location
    assert location is not None
    assert location.source == said
