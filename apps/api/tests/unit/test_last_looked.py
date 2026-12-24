"""When a person last looked at a diary, in words too coarse to be a time."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from app.services.last_looked import BEFORE_COUNTING, diary_day, last_looked_label
from app.services.tier import PLAN_LIMITS


@pytest.mark.parametrize(
    ("looked", "today", "label"),
    [
        (None, date(2026, 12, 22), "not_yet"),
        # In the diary since before looks were counted: nothing is said until they look.
        (BEFORE_COUNTING, date(2026, 12, 22), None),
        (date(2026, 12, 22), date(2026, 12, 22), "today"),
        (date(2026, 12, 21), date(2026, 12, 22), "this_week"),
        (date(2026, 12, 16), date(2026, 12, 22), "this_week"),
        (date(2026, 12, 15), date(2026, 12, 22), "this_month"),
        (date(2026, 12, 1), date(2026, 12, 31), "this_month"),
        # Over a month's end: recent is still "this week", older is never "this month".
        (date(2026, 11, 30), date(2026, 12, 2), "this_week"),
        (date(2026, 11, 24), date(2026, 12, 2), "before_this_month"),
        (date(2026, 12, 31), date(2027, 1, 1), "this_week"),
        (date(2025, 12, 22), date(2026, 12, 22), "before_this_month"),
        # The diary moved to a zone that is a day behind: never a day in the future.
        (date(2026, 12, 23), date(2026, 12, 22), "today"),
    ],
)
def test_label(looked: date | None, today: date, label: str | None) -> None:
    assert last_looked_label(looked, today) == label


def test_the_day_is_the_diarys_own() -> None:
    now = datetime(2026, 12, 22, 7, 30, tzinfo=UTC)
    assert diary_day("UTC", now) == date(2026, 12, 22)
    assert diary_day("America/Los_Angeles", now) == date(2026, 12, 21)
    assert diary_day("Not/AZone", now) == date(2026, 12, 22)


def test_paid_plans_only() -> None:
    assert {t: p.last_looked for t, p in PLAN_LIMITS.items()} == {
        "free": False,
        "plus": True,
        "family": True,
    }
