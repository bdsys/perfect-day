"""How old the child was on an entry's date, and which birth dates are refused."""

from __future__ import annotations

import re
from datetime import date, timedelta

import pytest

from app.services.child_age import birth_date_problem, child_age

BORN = date(2023, 3, 14)


@pytest.mark.parametrize(
    ("day", "text"),
    [
        (date(2023, 3, 13), None),
        (date(2023, 3, 14), "Born today"),
        (date(2023, 3, 15), "1 day old"),
        (date(2023, 3, 27), "13 days old"),
        (date(2023, 3, 28), "2 weeks old"),
        (date(2023, 5, 13), "8 weeks old"),
        (date(2023, 5, 14), "2 months old"),
        (date(2024, 3, 13), "11 months old"),
        (date(2024, 3, 14), "1st birthday today"),
        (date(2024, 3, 15), "12 months old"),
        (date(2025, 3, 13), "23 months old"),
        (date(2025, 3, 14), "2nd birthday today"),
        (date(2025, 3, 15), "2 years old"),
        (date(2025, 4, 14), "2 years, 1 month"),
        (date(2026, 3, 14), "3rd birthday today"),
        (date(2026, 5, 16), "3 years, 2 months"),
        (date(2027, 3, 13), "3 years, 11 months"),
        (date(2034, 3, 14), "11th birthday today"),
        (date(2035, 3, 14), "12th birthday today"),
        (date(2036, 3, 14), "13th birthday today"),
        (date(2044, 3, 14), "21st birthday today"),
        (date(2045, 3, 14), "22nd birthday today"),
    ],
)
def test_wording(day: date, text: str | None):
    assert child_age(BORN, day) == text


@pytest.mark.parametrize(
    ("day", "text"),
    [
        (date(2025, 2, 27), "11 months old"),
        (date(2025, 2, 28), "1st birthday today"),
        (date(2025, 3, 1), "12 months old"),
        (date(2028, 2, 28), "3 years, 11 months"),
        (date(2028, 2, 29), "4th birthday today"),
        (date(2024, 4, 29), "2 months old"),
    ],
)
def test_born_on_february_29(day: date, text: str):
    assert child_age(date(2024, 2, 29), day) == text


def test_born_on_the_31st_a_month_is_complete_on_a_short_months_last_day():
    born = date(2024, 12, 31)
    assert child_age(born, date(2025, 2, 27)) == "8 weeks old"
    assert child_age(born, date(2025, 2, 28)) == "2 months old"
    assert child_age(born, date(2025, 4, 30)) == "4 months old"


@pytest.mark.parametrize(
    ("start", "end", "text"),
    [
        (date(2026, 5, 16), date(2026, 5, 16), "3 years, 2 months"),
        (date(2026, 5, 13), date(2026, 5, 20), "3 years, 1 month"),  # the first day's age
        (date(2024, 3, 12), date(2024, 3, 16), "1st birthday"),
        (date(2024, 3, 14), date(2024, 3, 16), "1st birthday"),
        (date(2024, 3, 12), date(2024, 3, 14), "1st birthday"),
        (date(2024, 3, 15), date(2024, 3, 17), "12 months old"),
        (date(2025, 12, 30), date(2026, 3, 20), "3rd birthday"),  # over a new year
        (date(2023, 3, 12), date(2023, 3, 16), "Newborn"),
        (date(2023, 3, 14), date(2023, 3, 16), "Newborn"),
        (date(2023, 3, 10), date(2023, 3, 13), None),
    ],
)
def test_entries_over_several_days(start: date, end: date, text: str | None):
    assert child_age(BORN, start, end) == text


def test_never_fails_on_any_day():
    """Every day of nine years, for births on every kind of day: always a sensible text."""
    for born in (date(2024, 2, 29), date(2023, 12, 31), date(2023, 1, 1), date(2023, 8, 30)):
        birthdays = 0
        for n in range(365 * 9):
            text = child_age(born, born + timedelta(days=n))
            assert text and not re.search(r"\b0 ", text), (born, n, text)
            birthdays += "birthday" in text
        assert birthdays == 8


def test_the_calendars_first_and_last_days_are_safe():
    assert child_age(BORN, date.min) is None
    assert child_age(BORN, date.max, date.max)
    assert child_age(BORN, date.min, date.max) == "Newborn"


def test_refused_birth_dates():
    today = date(2026, 12, 22)
    assert birth_date_problem(today, today) is None
    assert birth_date_problem(date(2026, 12, 23), today) == "birth_date_in_future"
    assert birth_date_problem(date(1926, 12, 22), today) is None
    assert birth_date_problem(date(1926, 12, 21), today) == "birth_date_too_old"
    assert birth_date_problem(date(203, 3, 14), today) == "birth_date_too_old"
    assert birth_date_problem(date(1928, 2, 29), date(2028, 2, 29)) is None
