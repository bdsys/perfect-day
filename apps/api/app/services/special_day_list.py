"""The special days Perfect Day can suggest an entry for (row 140), and when each one falls.

A US list, kept in code. Everybody starts with the same few on (`starts_on`), whatever their
name, place or calendar says: the app never guesses what a family observes.

A key is stored with a person's choice (`special_day_choices.day`), so it never changes.
What a family turns on or off can hint at its religion: no key or name goes into an address,
a log line, telemetry, the admin panel or an email.

Design: docs/superpowers/specs/2026-12-25-special-days-design.md. The child's own days
(birthday, half birthday, months of the first year) follow a diary's birth date and are in
special_days_child.py.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from uuid import UUID

from dateutil.easter import EASTER_ORTHODOX, easter

from app.services.special_day_table import TABLE

# A day is offered on the day itself and this long after it (Andrew, 2026-12-25).
OFFERED_AFTER = timedelta(days=3)

SUNDAY, MONDAY, THURSDAY = 6, 0, 3

# The dates of a day in one year. Usually one; Ramadan and the Eids can fall twice in a
# year, and a day from the table has none outside the table's years.
Dates = Callable[[int], tuple[date, ...]]


@dataclass(frozen=True)
class SpecialDay:
    key: str
    name: str  # on the card, in the bell and as the new entry's title
    dates: Dates
    starts_on: bool = False


@dataclass(frozen=True)
class Group:
    name: str
    days: tuple[SpecialDay, ...]


@dataclass(frozen=True)
class ChildsDay:
    """A day of the child a diary is about. Its dates come from the birth date."""

    key: str
    name: str  # in the diary's settings
    starts_on: bool = False


@dataclass(frozen=True)
class Occasion:
    """A special day on one date."""

    day: SpecialDay | ChildsDay
    on: date
    title: str  # on the card, in the bell and as the new entry's title
    diary_id: UUID | None = None  # whose child's day it is; None for a holiday


def _fixed(month: int, day: int) -> Dates:
    return lambda year: (date(year, month, day),)


def _nth(n: int, weekday: int, month: int) -> Dates:
    def dates(year: int) -> tuple[date, ...]:
        first = date(year, month, 1)
        return (first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1)),)

    return dates


def _last_monday_of_may(year: int) -> tuple[date, ...]:
    last = date(year, 5, 31)
    return (last - timedelta(days=last.weekday()),)


def _grandparents_day(year: int) -> tuple[date, ...]:
    """The Sunday after Labor Day, the first Monday of September."""
    (labor_day,) = _nth(1, MONDAY, 9)(year)
    return (labor_day + timedelta(days=6),)


def _from_easter(days: int) -> Dates:
    return lambda year: (easter(year) + timedelta(days=days),)


def _orthodox_easter(year: int) -> tuple[date, ...]:
    return (easter(year, EASTER_ORTHODOX),)


def _table(key: str) -> Dates:
    dates = tuple(date.fromisoformat(d) for d in TABLE[key])
    return lambda year: tuple(d for d in dates if d.year == year)


GROUPS: tuple[Group, ...] = (
    Group(
        "Everybody starts with these",
        (
            SpecialDay("new_years_day", "New Year’s Day", _fixed(1, 1), True),
            SpecialDay("valentines_day", "Valentine’s Day", _fixed(2, 14), True),
            SpecialDay("easter", "Easter Sunday", _from_easter(0), True),
            SpecialDay("mothers_day", "Mother’s Day", _nth(2, SUNDAY, 5), True),
            SpecialDay("fathers_day", "Father’s Day", _nth(3, SUNDAY, 6), True),
            SpecialDay("fourth_of_july", "Fourth of July", _fixed(7, 4), True),
            SpecialDay("halloween", "Halloween", _fixed(10, 31), True),
            SpecialDay("thanksgiving", "Thanksgiving", _nth(4, THURSDAY, 11), True),
            SpecialDay("christmas_eve", "Christmas Eve", _fixed(12, 24), True),
            SpecialDay("christmas_day", "Christmas Day", _fixed(12, 25), True),
            SpecialDay("new_years_eve", "New Year’s Eve", _fixed(12, 31), True),
        ),
    ),
    Group(
        "Around the year",
        (
            SpecialDay("mlk_day", "Martin Luther King Jr. Day", _nth(3, MONDAY, 1)),
            SpecialDay("groundhog_day", "Groundhog Day", _fixed(2, 2)),
            SpecialDay("st_patricks_day", "St. Patrick’s Day", _fixed(3, 17)),
            SpecialDay("april_fools_day", "April Fools’ Day", _fixed(4, 1)),
            SpecialDay("earth_day", "Earth Day", _fixed(4, 22)),
            SpecialDay("memorial_day", "Memorial Day", _last_monday_of_may),
            SpecialDay("juneteenth", "Juneteenth", _fixed(6, 19)),
            SpecialDay("labor_day", "Labor Day", _nth(1, MONDAY, 9)),
            SpecialDay("grandparents_day", "Grandparents Day", _grandparents_day),
            SpecialDay("veterans_day", "Veterans Day", _fixed(11, 11)),
        ),
    ),
    Group(
        "Christian",
        (
            SpecialDay("three_kings_day", "Three Kings Day", _fixed(1, 6)),
            SpecialDay("orthodox_christmas", "Orthodox Christmas", _fixed(1, 7)),
            SpecialDay("ash_wednesday", "Ash Wednesday", _from_easter(-46)),
            SpecialDay("palm_sunday", "Palm Sunday", _from_easter(-7)),
            SpecialDay("good_friday", "Good Friday", _from_easter(-2)),
            SpecialDay("orthodox_easter", "Orthodox Easter", _orthodox_easter),
            SpecialDay("st_nicholas_day", "St. Nicholas Day", _fixed(12, 6)),
        ),
    ),
    Group(
        "Jewish",
        (
            SpecialDay("purim", "Purim", _table("purim")),
            SpecialDay("passover", "First night of Passover", _table("passover")),
            SpecialDay("rosh_hashanah", "Rosh Hashanah", _table("rosh_hashanah")),
            SpecialDay("yom_kippur", "Yom Kippur", _table("yom_kippur")),
            SpecialDay("sukkot", "Sukkot", _table("sukkot")),
            SpecialDay("hanukkah", "First night of Hanukkah", _table("hanukkah")),
        ),
    ),
    Group(
        "Muslim",
        (
            SpecialDay("ramadan", "First day of Ramadan", _table("ramadan")),
            SpecialDay("eid_al_fitr", "Eid al-Fitr", _table("eid_al_fitr")),
            SpecialDay("eid_al_adha", "Eid al-Adha", _table("eid_al_adha")),
        ),
    ),
    Group(
        "Hindu, Sikh and Buddhist",
        (
            SpecialDay("holi", "Holi", _table("holi")),
            SpecialDay("vaisakhi", "Vaisakhi", _fixed(4, 14)),
            SpecialDay("raksha_bandhan", "Raksha Bandhan", _table("raksha_bandhan")),
            SpecialDay("vesak", "Vesak", _table("vesak")),
            SpecialDay("diwali", "Diwali", _table("diwali")),
        ),
    ),
    Group(
        "More traditions",
        (
            SpecialDay("lunar_new_year", "Lunar New Year", _table("lunar_new_year")),
            SpecialDay("nowruz", "Nowruz", _table("nowruz")),
            SpecialDay("mid_autumn", "Mid-Autumn Festival and Chuseok", _table("mid_autumn")),
            SpecialDay("day_of_the_dead", "Day of the Dead", _fixed(11, 2)),
            SpecialDay("kwanzaa", "First day of Kwanzaa", _fixed(12, 26)),
        ),
    ),
)

DAYS: dict[str, SpecialDay] = {day.key: day for group in GROUPS for day in group.days}


def occasions_on(today: date) -> list[Occasion]:
    """Every day of the list that may be offered on *today*, newest first; days on the same
    date in the order of the list. Early January looks back into the year before."""
    first = today - OFFERED_AFTER
    found = [
        Occasion(day, on, day.name)
        for day in DAYS.values()
        for year in sorted({first.year, today.year})
        for on in day.dates(year)
        if first <= on <= today
    ]
    return sorted(found, key=lambda o: o.on, reverse=True)


def next_date(day: SpecialDay, today: date) -> date | None:
    """The next time *day* comes, today included. None once its table has run out."""
    coming = (on for year in (today.year, today.year + 1) for on in day.dates(year) if on >= today)
    return min(coming, default=None)
