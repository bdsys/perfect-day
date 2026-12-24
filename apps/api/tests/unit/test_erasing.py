"""When something deleted is erased, and how an erased calendar event is recognised."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta, timezone

from app.models import Event
from app.services.erasing import ERASE_AFTER, erases_at, event_fingerprints
from app.workers.twins import are_twins

DIARY = uuid.uuid4()
START = datetime(2026, 11, 1, 16, 0, tzinfo=UTC)


def _event(external_id="a", title="Swim class", start=START, diary=DIARY, source=None, **payload):
    return Event(
        id=uuid.uuid4(),
        diary_id=diary,
        source=source or "google_calendar",
        external_id=external_id,
        occurred_at=start,
        payload={"summary": title, **payload},
    )


def test_thirty_days_from_the_deletion_or_from_the_release():
    release = datetime(2026, 12, 23, tzinfo=UTC)
    assert ERASE_AFTER == timedelta(days=30)
    after = release + timedelta(days=3)
    assert erases_at(after, release) == after + ERASE_AFTER
    assert erases_at(release - timedelta(days=200), release) == release + ERASE_AFTER


def test_an_unknown_release_never_erases_early():
    long_ago = datetime(2026, 1, 1, tzinfo=UTC)
    assert erases_at(long_ago, None) >= datetime.now(tz=UTC) + timedelta(days=29, hours=23)


def test_recognised_by_id_and_as_a_copy_exactly_when_twins_say_so():
    erased = _event(iCalUID="u")
    same_moment = START.astimezone(timezone(timedelta(hours=-8)))
    others = [
        _event("b", "SWIM  class", same_moment),  # the same title
        _event("b", "Other", iCalUID="u"),  # the same meeting
        _event("b", "Other", iCalUID="v"),
        _event("b", "Swim class", START + timedelta(hours=1), iCalUID="u"),
        _event("b", ""),
    ]
    for other in others:
        shared = bool(event_fingerprints(erased) & event_fingerprints(other))
        assert shared == are_twins(erased, other), other.payload
    moved = _event("a", "New name", START + timedelta(days=9))
    assert event_fingerprints(erased) & event_fingerprints(moved)


def test_no_title_matches_no_title_and_other_diaries_differ():
    assert not event_fingerprints(_event("a", "")) & event_fingerprints(_event("b", ""))
    assert not event_fingerprints(_event()) & event_fingerprints(_event(diary=uuid.uuid4()))
    assert event_fingerprints(_event(source="manual")) == set()


def test_a_fingerprint_says_nothing_by_itself():
    for fingerprint in event_fingerprints(_event()):
        assert len(fingerprint) == 64
        assert "swim" not in fingerprint.lower()
