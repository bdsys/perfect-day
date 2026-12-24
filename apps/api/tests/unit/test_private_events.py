"""What counts as private, and that no rule matches it."""

from __future__ import annotations

import pytest

from app.models import Event
from app.services.private_events import is_private, is_unread
from app.workers.rules import match_event

SWIM = {"field": "title", "op": "contains", "value": "swim"}


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"visibility": "private"}, True),
        ({"visibility": "confidential"}, True),
        ({"visibility": "public"}, False),
        ({"visibility": "default"}, False),
        ({}, False),  # stored before the flag was kept
        (None, False),
    ],
)
def test_is_private(payload, expected):
    assert is_private(payload) is expected


@pytest.mark.parametrize("condition", [SWIM, {"op": "OR", "children": [SWIM]}])
def test_no_rule_matches_a_private_event(condition):
    assert match_event(condition, {"summary": "Swim"}) is True
    assert match_event(condition, {"summary": "Swim", "visibility": "private"}) is False


@pytest.mark.parametrize(
    ("source", "payload", "expected"),
    [
        ("google_calendar", {}, True),
        ("google_calendar", None, True),
        ("google_calendar", {"visibility": None}, True),
        ("google_calendar", {"visibility": "unknown"}, True),  # no longer in Google
        ("google_calendar", {"visibility": "default"}, False),
        ("google_calendar", {"visibility": "private"}, False),
        ("other", {}, False),
    ],
)
def test_is_unread(source, payload, expected):
    """Stored before the mark was kept: it may be private."""
    assert is_unread(Event(source=source, payload=payload)) is expected
