"""Finding an entry of a diary again: by month (backlog P-7) and by its words (P-5).

Every read here starts from `findable`, so nothing it returns, a count or a month
included, can tell a viewer that a draft or a "Just for us" entry exists.
"""

from __future__ import annotations

import calendar
import unicodedata
import uuid
from datetime import date

from sqlalchemy import ColumnElement, extract, func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.models import Entry
from app.services.entry_access import seen_by

SEARCH_MAX_CHARS = 200
SEARCH_PAGE = 50
MAX_WORDS = 10  # more than this is looked for as one phrase
SNIPPET_BEFORE = 40
SNIPPET_CHARS = 160

_CURLY = "‘’‛“”„"
_STRAIGHT = "'''\"\"\""
_CURLY_TO_STRAIGHT = str.maketrans(_CURLY, _STRAIGHT)
_FIRST_ACCENT, _LAST_ACCENT = "\u0300", "\u036f"  # Unicode's combining accents


def findable(diary_id: uuid.UUID, role: str | None) -> list[ColumnElement[bool]]:
    """The diary's live entries the caller may know about. *role* is what
    `_get_diary_or_404` returned: None for the owner."""
    return [Entry.diary_id == diary_id, Entry.deleted_at.is_(None), seen_by(role)]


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
                    load_only(Entry.title, Entry.entry_date, Entry.entry_end_date, Entry.status)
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


def _plain(text: str) -> str:
    """Without accents and curly quotes. `_plain_sql` does the same in the database."""
    split = unicodedata.normalize("NFKD", text.translate(_CURLY_TO_STRAIGHT))
    return "".join(c for c in split if not _FIRST_ACCENT <= c <= _LAST_ACCENT)


def _plain_sql(text: ColumnElement[str]) -> ColumnElement[str]:
    split = func.normalize(func.translate(text, _CURLY, _STRAIGHT), literal_column("NFKD"))
    return func.regexp_replace(split, f"[{_FIRST_ACCENT}-{_LAST_ACCENT}]", "", "g")


def search_words(typed: str) -> list[str]:
    """The different words to look for; all of them have to be there."""
    # Postgres can't take a null character.
    words = _plain(typed.replace("\x00", " ")).split()
    different: dict[str, str] = {}
    for word in words:
        different.setdefault(word.casefold(), word)
    return list(different.values()) if len(different) <= MAX_WORDS else [" ".join(words)]


def snippet(body: str | None, words: list[str]) -> str:
    """The part of the text around the first word found in it, else its beginning."""
    text = " ".join((body or "").split())
    # One folded character per item, and where in `text` it came from: folding changes lengths.
    folded: list[str] = []
    came_from: list[int] = []
    for i, char in enumerate(text):
        plain = char.lower() if char.isascii() else _plain(char).lower()
        folded.extend(plain)
        came_from.extend([i] * len(plain))
    haystack = "".join(folded)
    found = [at for at in (haystack.find(w.lower()) for w in words) if at >= 0]
    match = came_from[min(found)] if found else 0

    start = max(0, match - SNIPPET_BEFORE)
    if start:
        space = text.find(" ", start, match)
        start = space + 1 if space >= 0 else start
    end = min(len(text), start + SNIPPET_CHARS)
    if end < len(text):
        space = text.rfind(" ", match + 1, end)
        end = space if space > 0 else end
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


async def entries_near(
    db: AsyncSession, diary_ids: list[uuid.UUID], near: date | None, words: list[str], most: int
) -> list[Entry]:
    """Live entries of these diaries with every word in their title or text, those nearest to
    a day first, else the newest. The caller may edit every one of the diaries."""
    text = _plain_sql(func.concat(Entry.title, "\n", Entry.body_markdown))
    last = func.coalesce(Entry.entry_end_date, Entry.entry_date)
    order: list[ColumnElement] = [
        Entry.entry_date.desc(),
        Entry.created_at.desc(),
        Entry.id.desc(),
    ]
    if near is not None:
        order.insert(0, func.greatest(0, Entry.entry_date - near, near - last))
    rows = await db.scalars(
        select(Entry)
        .options(
            load_only(
                Entry.title, Entry.diary_id, Entry.entry_date, Entry.entry_end_date, Entry.status
            )
        )
        .where(
            Entry.diary_id.in_(diary_ids),
            Entry.deleted_at.is_(None),
            *(func.strpos(func.lower(text), func.lower(w)) > 0 for w in words),
        )
        .order_by(*order)
        .limit(most)
    )
    return list(rows.all())


async def search_entries(
    db: AsyncSession, visible: list[ColumnElement[bool]], words: list[str]
) -> tuple[list[Entry], bool]:
    """The newest entries with every word in their title or text, and whether there are more.

    `strpos` has no wildcards, so `%` and `_` are ordinary characters. The words are always
    bound parameters: never in the SQL, which telemetry exports."""
    text = _plain_sql(func.concat(Entry.title, "\n", Entry.body_markdown))
    rows = await db.scalars(
        select(Entry)
        .options(
            load_only(
                Entry.title,
                Entry.body_markdown,
                Entry.entry_date,
                Entry.entry_end_date,
                Entry.status,
            )
        )
        .where(*visible, *(func.strpos(func.lower(text), func.lower(w)) > 0 for w in words))
        .order_by(Entry.entry_date.desc(), Entry.created_at.desc(), Entry.id.desc())
        .limit(SEARCH_PAGE + 1)
    )
    found = list(rows.all())
    return found[:SEARCH_PAGE], len(found) > SEARCH_PAGE
