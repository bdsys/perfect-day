"""The child's own special days (row 140): when they fall, and what they are called."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.services.child_age import child_age
from app.services.special_day_list import DAYS
from app.services.special_days import Choice, _wanted
from app.services.special_days_child import CHILDS_DAYS, childs_occasions, days_to_choose


def diary(born: str | None, name: str | None = "Emma", relation: str = "child"):
    return SimpleNamespace(
        id=uuid.UUID(int=1),
        birth_date=date.fromisoformat(born) if born else None,
        subject_name=name,
        subject_relation=relation,
    )


def offered(d, today: str) -> list[tuple[str, str, str]]:
    return [
        (o.day.key, o.title, o.on.isoformat())
        for o in childs_occasions(d, date.fromisoformat(today))
    ]


def every_one(d, first: str, days: int) -> list[tuple[str, str]]:
    """Each occasion of *days* days, on the day itself."""
    start = date.fromisoformat(first)
    return [
        (o.title, o.on.isoformat())
        for n in range(days)
        for o in childs_occasions(d, start + timedelta(days=n))
        if o.on == start + timedelta(days=n)
    ]


def test_the_days_and_which_are_on():
    assert {k: d.starts_on for k, d in CHILDS_DAYS.items()} == {
        "birthday": True,
        "half_birthday": False,
        "first_year_months": False,
    }
    assert not CHILDS_DAYS.keys() & DAYS.keys()


def test_a_birthday_is_offered_that_day_and_three_after():
    d = diary("2023-03-14")
    birthday = [("birthday", "Emma’s birthday", "2027-03-14")]
    assert offered(d, "2027-03-13") == []
    assert offered(d, "2027-03-14") == birthday
    assert offered(d, "2027-03-17") == birthday
    assert offered(d, "2027-03-18") == []


def test_a_birthday_over_new_year():
    d = diary("2023-12-30")
    assert offered(d, "2028-01-02") == [("birthday", "Emma’s birthday", "2027-12-30")]
    assert offered(d, "2028-01-03") == []


def test_the_first_year():
    """No day of birth, a title a month, the first birthday, then only halves and birthdays."""
    assert every_one(diary("2026-05-20"), "2026-05-20", 800) == [
        ("1 month old", "2026-06-20"),
        ("2 months old", "2026-07-20"),
        ("3 months old", "2026-08-20"),
        ("4 months old", "2026-09-20"),
        ("5 months old", "2026-10-20"),
        ("6 months old", "2026-11-20"),
        ("Emma’s half birthday", "2026-11-20"),
        ("7 months old", "2026-12-20"),
        ("8 months old", "2027-01-20"),
        ("9 months old", "2027-02-20"),
        ("10 months old", "2027-03-20"),
        ("11 months old", "2027-04-20"),
        ("Emma’s birthday", "2027-05-20"),
        ("Emma’s half birthday", "2027-11-20"),
        ("Emma’s birthday", "2028-05-20"),
    ]


def test_born_on_february_29():
    birthdays = [
        on
        for title, on in every_one(diary("2024-02-29"), "2025-01-01", 1530)
        if title == "Emma’s birthday"
    ]
    assert birthdays == ["2025-02-28", "2026-02-28", "2027-02-28", "2028-02-29", "2029-02-28"]
    assert offered(diary("2024-02-29"), "2027-08-29")[0][2] == "2027-08-29"


def test_born_on_the_31st():
    dates = [
        on
        for title, on in every_one(diary("2026-08-31"), "2026-08-31", 366)
        if title.endswith("old")
    ]
    assert dates == [
        "2026-09-30", "2026-10-31", "2026-11-30", "2026-12-31", "2027-01-31", "2027-02-28",
        "2027-03-31", "2027-04-30", "2027-05-31", "2027-06-30", "2027-07-31",
    ]  # fmt: skip
    # February's is still offered in March, in the month after its own.
    assert offered(diary("2026-08-31"), "2027-03-03")[0][2] == "2027-02-28"


@pytest.mark.parametrize("born", ["2026-01-31", "2024-02-29", "2026-12-30", "2026-05-01"])
def test_the_title_agrees_with_the_age_beside_the_entry(born):
    """From two months on; before that the age is in days and weeks."""
    checked = 0
    for title, on in every_one(diary(born), born, 366):
        if title.endswith("months old"):
            assert child_age(date.fromisoformat(born), date.fromisoformat(on)) == title
            checked += 1
        if title.endswith("’s birthday"):
            age = child_age(date.fromisoformat(born), date.fromisoformat(on))
            assert age == "1st birthday today"
            checked += 1
    assert checked == 11


@pytest.mark.parametrize("name", [None, "", "  "])
def test_without_a_name(name):
    assert offered(diary("2023-03-14", name), "2027-03-14")[0][1] == "Birthday"
    assert offered(diary("2023-03-14", name), "2027-09-14")[0][1] == "Half birthday"


def test_nothing_without_a_childs_birth_date_or_before_it():
    assert offered(diary(None), "2027-03-14") == []
    assert offered(diary("2023-03-14", relation="family"), "2027-03-14") == []
    # A date still to come, as after a move to a time zone behind.
    assert every_one(diary("2027-03-14"), "2026-01-01", 440) == []


def test_at_six_months_with_both_on_it_is_one_day():
    d = diary("2026-05-20")
    six = childs_occasions(d, date(2026, 11, 21))
    on = {(d.id, k): Choice(True, None) for k in ("half_birthday", "first_year_months")}
    assert [o.title for o in _wanted(six, on)] == ["6 months old"]
    del on[(d.id, "first_year_months")]
    assert [o.title for o in _wanted(six, on)] == ["Emma’s half birthday"]
    # Passed on once, it doesn't come back under its other name.
    on = {
        (d.id, "half_birthday"): Choice(True, None),
        (d.id, "first_year_months"): Choice(True, date(2026, 11, 20)),
    }
    assert _wanted(six, on) == []


def test_the_months_can_be_chosen_until_they_are_over():
    def keys(d, today: str) -> list[str]:
        return [day.key for day in days_to_choose(d, date.fromisoformat(today))]

    baby = diary("2026-05-20")
    assert keys(baby, "2027-04-23") == ["birthday", "half_birthday", "first_year_months"]
    assert keys(baby, "2027-04-24") == ["birthday", "half_birthday"]
    assert len(keys(diary(None), "2027-04-24")) == 3  # no date yet: it may be a baby
