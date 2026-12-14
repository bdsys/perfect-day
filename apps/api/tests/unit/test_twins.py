"""Which calendar events are copies of one happening (row 101, workers/twins.py)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import permutations

import pytest

from app.workers.twins import are_twins, collapse

FOUR_PM = datetime(2026, 12, 1, 16, 0, tzinfo=UTC)


@dataclass
class Ev:
    summary: str = "Swim lesson"
    occurred_at: datetime | None = FOUR_PM
    source: str = "google_calendar"
    ical_uid: str | None = None
    location: str = ""
    attendees: list = field(default_factory=list)
    id: uuid.UUID = field(default_factory=uuid.uuid4)

    @property
    def payload(self) -> dict:
        p: dict = {"summary": self.summary, "location": self.location, "attendees": self.attendees}
        if self.ical_uid:
            p["iCalUID"] = self.ical_uid
        return p


class TestAreTwins:
    def test_same_title_and_start(self):
        assert are_twins(Ev(), Ev())

    def test_title_compares_as_rules_do(self):
        assert are_twins(Ev(summary="Emma’s  swim"), Ev(summary="emma's swim"))

    def test_different_title_is_not_a_twin(self):
        assert not are_twins(Ev(summary="Swim lesson"), Ev(summary="Piano"))

    def test_different_start_is_not_a_twin(self):
        assert not are_twins(Ev(), Ev(occurred_at=FOUR_PM + timedelta(minutes=30)))

    def test_same_ical_uid_with_another_title(self):
        assert are_twins(
            Ev(summary="Swim", ical_uid="abc@google.com"),
            Ev(summary="Emma swim (from Dad)", ical_uid="abc@google.com"),
        )

    def test_same_ical_uid_at_another_time_is_another_instance(self):
        # Every instance of a recurring event carries the series' iCalUID.
        assert not are_twins(
            Ev(summary="A", ical_uid="series@google.com"),
            Ev(summary="B", ical_uid="series@google.com", occurred_at=FOUR_PM + timedelta(days=7)),
        )

    def test_empty_titles_match_nothing(self):
        assert not are_twins(Ev(summary=""), Ev(summary="  "))

    def test_no_start_matches_nothing(self):
        assert not are_twins(Ev(occurred_at=None), Ev(occurred_at=None))

    def test_only_calendar_events(self):
        assert not are_twins(Ev(source="photo"), Ev(source="photo"))

    def test_an_event_is_not_its_own_twin(self):
        event = Ev()
        assert not are_twins(event, event)


class TestCollapse:
    def test_keeps_one_per_happening_in_order(self):
        swim, piano, swim_again = Ev(), Ev(summary="Piano", occurred_at=FOUR_PM), Ev()
        assert collapse([swim, piano, swim_again]) == [swim, piano]

    def test_the_copy_with_most_details_stands_for_the_others(self):
        bare = Ev()
        with_place = Ev(location="Rec center pool")
        assert collapse([bare, with_place]) == [with_place]

    def test_more_guests_wins_when_neither_has_a_place(self):
        bare = Ev()
        with_guests = Ev(attendees=[{"displayName": "Dad"}])
        assert collapse([bare, with_guests]) == [with_guests]

    @pytest.mark.parametrize("order", list(permutations(range(3))))
    def test_copies_matching_in_a_chain_are_one(self, order):
        # The last shares an iCalUID with the first and a title with the second.
        chain = [
            Ev(summary="Swim", ical_uid="u1"),
            Ev(summary="Emma swim"),
            Ev(summary="Emma swim", ical_uid="u1"),
        ]
        assert len(collapse([chain[i] for i in order])) == 1

    def test_nothing_to_collapse(self):
        events = [Ev(summary="A"), Ev(summary="B")]
        assert collapse(events) == events
