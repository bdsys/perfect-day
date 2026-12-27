"""The child's own special days (row 140): birthday, half birthday, and the months of the
first year. They follow the birth date of a diary about a child, so each diary has its own.

Their titles give the birth date away: "5 months old" beside an entry's date is the whole of
it. Only the owner is sent the date itself; an editor is offered the finished suggestion, and
the AI is sent neither (`Entry.title_kept_from_ai`). Never log a title or a date from here.
"""

from __future__ import annotations

from datetime import date

from app.models import Diary
from app.services.child_age import childs_birth_date, months_after
from app.services.special_day_list import OFFERED_AFTER, ChildsDay, Occasion

BIRTHDAY = ChildsDay("birthday", "Their birthday", True)
HALF_BIRTHDAY = ChildsDay("half_birthday", "Their half birthday")
MONTHS = ChildsDay("first_year_months", "Each month of their first year (“5 months old”)")

CHILDS_DAYS: dict[str, ChildsDay] = {d.key: d for d in (BIRTHDAY, HALF_BIRTHDAY, MONTHS)}


def childs_occasions(diary: Diary, today: date) -> list[Occasion]:
    """The child's days that may be offered on *today*, newest first. Not the day of birth
    itself. A month without the day they were born on has it on its last day, as the age
    beside an entry does: February 29 is February 28, the 31st the 30th."""
    born = childs_birth_date(diary)
    if born is None:
        return []
    name = (diary.subject_name or "").strip()
    first = today - OFFERED_AFTER
    found = []
    for year, month in sorted({(first.year, first.month), (today.year, today.month)}):
        age = (year - born.year) * 12 + month - born.month  # in months, on its day this month
        on = months_after(born, age)
        if age < 1 or not first <= on <= today:
            continue
        if age < 12:
            title = f"{age} month{'' if age == 1 else 's'} old"
            found.append(Occasion(MONTHS, on, title, diary.id))
        if age % 12 == 0:
            title = f"{name}’s birthday" if name else "Birthday"
            found.append(Occasion(BIRTHDAY, on, title, diary.id))
        if age % 12 == 6:
            title = f"{name}’s half birthday" if name else "Half birthday"
            found.append(Occasion(HALF_BIRTHDAY, on, title, diary.id))
    return sorted(found, key=lambda o: o.on, reverse=True)


def days_to_choose(diary: Diary, today: date) -> list[ChildsDay]:
    """The days for the boxes in the diary's settings: without the months once they are over."""
    born = childs_birth_date(diary)
    if born is not None and today > months_after(born, 11) + OFFERED_AFTER:
        return [BIRTHDAY, HALF_BIRTHDAY]
    return [BIRTHDAY, HALF_BIRTHDAY, MONTHS]
