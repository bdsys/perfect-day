"""P-1: which earlier days count as "this day", and as "a month ago"."""

from __future__ import annotations

from datetime import date

import pytest

from app.services.on_this_day import month_before, this_day_in_earlier_years, year_before


def test_an_ordinary_day_is_the_same_day_each_year_closest_first():
    days = this_day_in_earlier_years(date(2026, 12, 22))
    assert days[:3] == [date(2025, 12, 22), date(2024, 12, 22), date(2023, 12, 22)]
    assert len(days) == 100


def test_28_february_takes_in_the_29th_when_this_year_has_none():
    days = this_day_in_earlier_years(date(2027, 2, 28))
    assert days[:5] == [
        date(2026, 2, 28), date(2025, 2, 28), date(2024, 2, 29), date(2024, 2, 28),
        date(2023, 2, 28),
    ]  # fmt: skip


def test_in_a_leap_year_each_day_keeps_its_own():
    assert date(2024, 2, 29) not in this_day_in_earlier_years(date(2028, 2, 28))
    assert this_day_in_earlier_years(date(2028, 2, 29))[:2] == [
        date(2024, 2, 29),
        date(2020, 2, 29),
    ]


@pytest.mark.parametrize(
    ("today", "month_ago"),
    [
        (date(2026, 12, 22), date(2026, 11, 22)),
        (date(2027, 1, 5), date(2026, 12, 5)),
        (date(2027, 3, 31), None),
        (date(2027, 3, 29), None),
        (date(2028, 3, 29), date(2028, 2, 29)),
    ],
)
def test_a_month_ago_is_the_same_day_number_or_nothing(today, month_ago):
    assert month_before(today) == month_ago


def test_a_year_before_29_february_is_the_28th():
    assert year_before(date(2028, 2, 29)) == date(2027, 2, 28)
    assert year_before(date(2027, 1, 1)) == date(2026, 1, 1)
