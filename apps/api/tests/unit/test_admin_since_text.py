"""The "since" part of a Needs attention line: a time today, a date and time before that."""

from __future__ import annotations

from datetime import UTC, datetime

from app.admin.health_watch import since_text


def test_same_day_shows_only_the_time():
    now = datetime(2026, 12, 19, 21, 11, tzinfo=UTC)
    assert since_text(datetime(2026, 12, 19, 21, 8, tzinfo=UTC), now).startswith(
        "since 21:08 UTC ("
    )


def test_just_after_midnight_shows_the_date_too():
    now = datetime(2026, 12, 19, 0, 1, tzinfo=UTC)
    assert since_text(datetime(2026, 12, 18, 23, 58, tzinfo=UTC), now).startswith(
        "since 2026-12-18 23:58 UTC ("
    )
