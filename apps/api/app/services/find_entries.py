"""Finding an entry of a diary again: by month (backlog P-7).

Every read here starts from `findable`, so nothing it returns, a count or a month
included, can tell a viewer that a draft exists.
"""

from __future__ import annotations

import calendar
import uuid
from datetime import date

from sqlalchemy import ColumnElement, extract, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.models import Entry


def findable(diary_id: uuid.UUID, role: str | None) -> list[ColumnElement[bool]]:
    """The diary's live entries the caller may know about. *role* is what
    `_get_diary_or_404` returned: None for the owner."""
    conditions = [Entry.diary_id == diary_id, Entry.deleted_at.is_(None)]
    # Anyone but the owner and an editor: published only, so an unknown role sees least.
    if role not in (None, "editor"):
        conditions.append(Entry.status == "published")
    return conditions


async def months_with_entries(
    db: AsyncSession, visible: list[ColumnElement[bool]]
) -> tuple[list[date], date | None]:
    """The months an entry starts in, oldest first, as their first days; and the last day
    any entry covers."""
    year, month = extract("year", Entry.entry_date), extract("month", Entry.entry_date)
    rows = (
        await db.execute(
            select(year, month, func.max(func.coalesce(Entry.entry_end_date, Entry.entry_date)))
            .where(*visible)
            .group_by(year, month)
            .order_by(year, month)
        )
    ).all()
    return [date(int(y), int(m), 1) for y, m, _ in rows], max((r[2] for r in rows), default=None)


async def entries_in_month(
    db: AsyncSession, visible: list[ColumnElement[bool]], first_day: date
) -> list[Entry]:
    """Entries that cover any day of the month, in calendar order, without
    their text: the month view shows only dates and titles."""
    last_day = first_day.replace(day=calendar.monthrange(first_day.year, first_day.month)[1])
    return list(
        (
            await db.scalars(
                select(Entry)
                .options(
                    load_only(
                        Entry.title, Entry.entry_date, Entry.entry_end_date, Entry.status
                    )
                )
                .where(
                    *visible,
                    Entry.entry_date <= last_day,
                    func.coalesce(Entry.entry_end_date, Entry.entry_date) >= first_day,
                )
                .order_by(Entry.entry_date, Entry.created_at, Entry.id)
            )
        ).all()
    )
