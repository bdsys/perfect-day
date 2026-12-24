"""Phone notices: the words, and the quiet hours."""

from __future__ import annotations

from datetime import time

import pytest

from app.services.entry_notices import QUIET_END, QUIET_START, in_quiet_hours, title_for


@pytest.mark.parametrize(
    ("name", "several", "title"),
    [
        ("Dad", False, "A new entry from Dad"),
        ("Dad", True, "New entries from Dad"),
        ("  Aunt \n Jo ", False, "A new entry from Aunt Jo"),
        (None, False, "A new entry on Perfect Day"),
        ("   ", True, "New entries on Perfect Day"),
        ("x" * 100, False, "A new entry from " + "x" * 59 + "…"),
    ],
)
def test_title(name, several, title):
    assert title_for(name, several) == title


@pytest.mark.parametrize(
    ("at", "quiet"),
    [
        (time(19, 59), False),
        (time(20, 0), True),
        (time(23, 59), True),
        (time(0, 0), True),
        (time(6, 59), True),
        (time(7, 0), False),
        (time(12, 0), False),
    ],
)
def test_night(at, quiet):
    assert in_quiet_hours(at, QUIET_START, QUIET_END) is quiet


def test_quiet_hours_within_one_day_and_none_at_all():
    assert in_quiet_hours(time(13, 0), time(12, 0), time(14, 0))
    assert not in_quiet_hours(time(14, 0), time(12, 0), time(14, 0))
    assert not in_quiet_hours(time(7, 0), time(7, 0), time(7, 0))
