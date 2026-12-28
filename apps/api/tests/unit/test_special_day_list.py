"""The special days (row 140): which there are, when they fall, and how long each is offered."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from app.services.special_day_list import DAYS, GROUPS, next_date, occasions_on
from app.services.special_day_table import FIRST_YEAR, LAST_YEAR, TABLE

TABLE_YEARS = range(FIRST_YEAR, LAST_YEAR + 1)


def on(key: str, year: int) -> list[str]:
    return [d.isoformat() for d in DAYS[key].dates(year)]


def test_the_list_is_the_one_agreed():
    # 50 in the design, less the child's birthday, half birthday and months (part 2).
    assert [(g.name, len(g.days)) for g in GROUPS] == [
        ("Everybody starts with these", 11),
        ("Around the year", 10),
        ("Christian", 7),
        ("Jewish", 6),
        ("Muslim", 3),
        ("Hindu, Sikh and Buddhist", 5),
        ("More traditions", 5),
    ]
    assert len(DAYS) == 47  # no key twice
    assert {k for k, d in DAYS.items() if d.starts_on} == {d.key for d in GROUPS[0].days}


# 2027 as timeanddate.com's US calendar has it, or the source named in special_day_table.py.
DATES_2027 = {
    "easter": "2027-03-28",
    "mothers_day": "2027-05-09",
    "fathers_day": "2027-06-20",
    "thanksgiving": "2027-11-25",
    "mlk_day": "2027-01-18",
    "memorial_day": "2027-05-31",
    "labor_day": "2027-09-06",
    "grandparents_day": "2027-09-12",
    "ash_wednesday": "2027-02-10",
    "palm_sunday": "2027-03-21",
    "good_friday": "2027-03-26",
    "orthodox_easter": "2027-05-02",
    "purim": "2027-03-23",
    "passover": "2027-04-21",
    "hanukkah": "2027-12-24",
    "rosh_hashanah": "2027-10-02",
    "ramadan": "2027-02-08",
    "eid_al_fitr": "2027-03-09",
    "eid_al_adha": "2027-05-16",
    "holi": "2027-03-22",
    "vaisakhi": "2027-04-14",
    "raksha_bandhan": "2027-08-16",
    "vesak": "2027-05-20",
    "diwali": "2027-10-28",
    "lunar_new_year": "2027-02-06",
    "nowruz": "2027-03-21",
    "mid_autumn": "2027-09-15",
}


@pytest.mark.parametrize(("key", "expected"), DATES_2027.items())
def test_dates_in_2027(key, expected):
    assert on(key, 2027) == [expected]


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        # From timeanddate.com's US calendar, 2026-12-27.
        ("mlk_day", ["2028-01-17", "2029-01-15"]),
        ("memorial_day", ["2028-05-29", "2029-05-28"]),
        ("labor_day", ["2028-09-04", "2029-09-03"]),
        ("thanksgiving", ["2028-11-23", "2029-11-22"]),
        ("easter", ["2028-04-16", "2029-04-01"]),
        ("orthodox_easter", ["2028-04-16", "2029-04-08"]),
        ("mothers_day", ["2028-05-14", "2029-05-13"]),
        ("fathers_day", ["2028-06-18", "2029-06-17"]),
        ("grandparents_day", ["2028-09-10", "2029-09-09"]),
    ],
)
def test_moving_dates_in_2028_and_2029(key, expected):
    assert on(key, 2028) + on(key, 2029) == expected


def test_the_table_covers_every_year_in_order():
    twice = {("ramadan", 2030), ("eid_al_fitr", 2033)}
    for key, dates in TABLE.items():
        assert list(dates) == sorted(set(dates)), key
        for year in TABLE_YEARS:
            assert len(on(key, year)) == (2 if (key, year) in twice else 1), (key, year)


def test_dates_that_hang_together():
    """A mistyped digit in the table shows as a broken distance between two days."""

    def the(key, year):
        return DAYS[key].dates(year)[0]

    for year in TABLE_YEARS:
        new_year = the("rosh_hashanah", year)
        assert the("yom_kippur", year) - new_year == timedelta(days=9)
        assert the("sukkot", year) - new_year == timedelta(days=14)
        # Passover's first evening is always 164 days before Rosh Hashanah, Purim 29 before it.
        assert new_year - the("passover", year) == timedelta(days=164)
        assert the("passover", year) - the("purim", year) == timedelta(days=29)
        assert the("nowruz", year) in (date(year, 3, 20), date(year, 3, 21))
        assert the("vesak", year).month == 5
    starts, ends = TABLE["ramadan"], TABLE["eid_al_fitr"]
    for start, end in zip(starts, ends, strict=True):
        assert (date.fromisoformat(end) - date.fromisoformat(start)).days in (29, 30)
    for end, feast in zip(ends, TABLE["eid_al_adha"], strict=False):
        assert 66 <= (date.fromisoformat(feast) - date.fromisoformat(end)).days <= 70


def test_the_table_has_a_year_left():
    """Failing? The dates in special_day_table.py run out in less than a year. Add ten more
    years from the calendars named at the top of that file."""
    today = datetime.now(UTC).date()
    assert date(LAST_YEAR, 12, 31) - today >= timedelta(days=365)


def offered(today: date) -> list[tuple[str, str]]:
    return [(o.day.key, o.on.isoformat()) for o in occasions_on(today) if o.day.starts_on]


def test_a_day_is_offered_on_the_day_and_three_days_after():
    eve, day = ("christmas_eve", "2027-12-24"), ("christmas_day", "2027-12-25")
    assert offered(date(2027, 12, 23)) == []
    assert offered(date(2027, 12, 24)) == [eve]
    assert offered(date(2027, 12, 25)) == [day, eve]  # newest first
    assert offered(date(2027, 12, 27)) == [day, eve]
    assert offered(date(2027, 12, 28)) == [day]
    assert offered(date(2027, 12, 29)) == []


def test_new_years_eve_is_offered_into_january():
    eve, day = ("new_years_eve", "2026-12-31"), ("new_years_day", "2027-01-01")
    assert offered(date(2026, 12, 30)) == []
    assert offered(date(2026, 12, 31)) == [eve]
    assert offered(date(2027, 1, 1)) == [day, eve]
    assert offered(date(2027, 1, 3)) == [day, eve]
    assert offered(date(2027, 1, 4)) == [day]
    assert offered(date(2027, 1, 5)) == []


def test_outside_the_tables_years_a_day_is_quietly_missing():
    """The table starts in 2027: nothing in it falls in the last days of 2026, and the page
    already shows its first date."""
    last_days = {o.day.key for d in range(27, 32) for o in occasions_on(date(2026, 12, d))}
    assert last_days == {
        "christmas_eve", "christmas_day", "kwanzaa", "new_years_eve",
    }  # fmt: skip
    assert next_date(DAYS["diwali"], date(2026, 12, 27)) == date(2027, 10, 28)
    assert next_date(DAYS["diwali"], date(2036, 10, 18)) == date(2036, 10, 18)
    assert next_date(DAYS["diwali"], date(2036, 10, 19)) is None
    assert occasions_on(date(2040, 10, 20)) == []


def test_every_day_has_a_next_date():
    for today in (date(2026, 12, 27), date(2030, 6, 1), date(2035, 12, 31)):
        for day in DAYS.values():
            found = next_date(day, today)
            assert found is not None and today <= found <= today + timedelta(days=390), day.key
    # The second Ramadan of 2030, not the one of 2031.
    assert next_date(DAYS["ramadan"], date(2030, 2, 1)) == date(2030, 12, 25)
