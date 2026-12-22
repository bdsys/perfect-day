"""Dates relative to today, for tests that need a date near now but not a particular one.

Party and wish-list rules read the real clock in the diary's timezone: RSVPs close after
the party day, links close 7 days after it, "coming up" covers the next 42 days. A test
that hard-codes a date passes until the calendar reaches it, then fails. Use these
helpers for any date that only has to be "a few days ahead" or "last week"; freeze the
clock (the code's `now=` arguments) when a test checks an exact edge.

`tz` is the diary's timezone. Diaries made by `make_shared_diary` (and so `_owner` in
the party and wish-list helpers) are UTC; `make_diary_for_user` defaults to
America/Chicago.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo


def today_in(tz: str = "UTC") -> date:
    """The diary's local date now."""
    return datetime.now(tz=UTC).astimezone(ZoneInfo(tz)).date()


def days_from_today(n: int, tz: str = "UTC") -> str:
    """The diary's local date `n` days from now (negative for the past), as YYYY-MM-DD."""
    return (today_in(tz) + timedelta(days=n)).isoformat()
