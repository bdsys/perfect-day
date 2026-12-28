"""How old the child was on an entry's day: arithmetic on two dates, never the AI.

Members of a diary are sent the finished text, never the birth date it comes from
(docs/superpowers/specs/2026-12-22-child-age-design.md).
"""

from __future__ import annotations

from calendar import monthrange
from datetime import date

from app.models import Diary

MAX_YEARS = 100  # further back is a slip of the keyboard (year 0203)


def _clamped(year: int, month: int, day: int) -> date:
    """That day, or the month's last when it has no such day (February 29, the 31st)."""
    return date(year, month, min(day, monthrange(year, month)[1]))


def months_after(born: date, months: int) -> date:
    """The day someone born on *born* is that many months old."""
    years, month = divmod(born.month - 1 + months, 12)
    return _clamped(born.year + years, month + 1, born.day)


def childs_birth_date(diary: Diary) -> date | None:
    """The birth date of the child *diary* is about, or None."""
    return diary.birth_date if diary.subject_relation == "child" else None


def _count(n: int, unit: str) -> str:
    return f"{n} {unit}" if n == 1 else f"{n} {unit}s"


def _ordinal(n: int) -> str:
    suffix = "th" if n % 100 in (11, 12, 13) else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _birthday_between(born: date, start: date, end: date) -> int | None:
    """Which birthday, if any, falls on these days. *start* is after the birth."""
    for year in range(max(start.year, born.year + 1), end.year + 1):
        if start <= _clamped(year, born.month, born.day) <= end:
            return year - born.year
    return None


def child_age(born: date, start: date, end: date | None = None) -> str | None:
    """The age to show beside an entry's date; None for an entry from before the birth.

    An entry over several days gives the age on its first day.
    """
    end = max(start, end or start)
    if end < born:
        return None
    one_day = start == end
    if start <= born:
        return "Born today" if one_day else "Newborn"
    birthday = _birthday_between(born, start, end)
    if birthday is not None:
        return f"{_ordinal(birthday)} birthday" + (" today" if one_day else "")

    months = (start.year - born.year) * 12 + start.month - born.month
    if start < _clamped(start.year, start.month, born.day):
        months -= 1
    if months < 2:
        days = (start - born).days
        # "old", because "5 days" beside a range of dates reads as how long it was.
        return f"{_count(days, 'day') if days < 14 else _count(days // 7, 'week')} old"
    if months < 24:
        return f"{_count(months, 'month')} old"
    years, rest = divmod(months, 12)
    return f"{_count(years, 'year')}, {_count(rest, 'month')}" if rest else f"{years} years old"


def entry_child_age(diary: Diary, start: date, end: date | None) -> str | None:
    """The same for an entry of *diary*: None unless it is about a child with a birth date."""
    born = childs_birth_date(diary)
    return None if born is None else child_age(born, start, end)


def birth_date_problem(born: date, today: date) -> str | None:
    """Why a birth date is refused, or None. *today* is the diary's own day."""
    if born > today:
        return "birth_date_in_future"
    if born < _clamped(today.year - MAX_YEARS, today.month, today.day):
        return "birth_date_too_old"
    return None
