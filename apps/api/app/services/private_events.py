"""Events marked private in Google: never an entry by themselves, only by a person's pick.

Andrew, 2026-12-22. ``visibility`` is kept in the event's payload as Google sends it.
"confidential" is an old spelling of "private". "default" follows the calendar's own setting,
which Google's API doesn't tell: it doesn't count as private.

A payload stored before migration 0058 has no ``visibility`` until its calendar is read again.
Such an event is *unread*: it may be private, so until then it is treated like a private one,
and the rules get their turn once it is known.

Where it is asked:
- ``rules.match_event``: no rule matches a private event. That covers scans, backfills, the
  name rule and its past picks, "apply to past days" and the preview.
- ``rules.evaluate_event_against_rules``: nor its copies in other calendars, nor an unread one.
- ``name_picks``: neither takes a place among the past events chosen.
- ``llm._generate_draft``: an automatic redraft leaves out an event that became private, and
  waits for one that is unread.
- ``rule_suggestions``: neither is among the examples the AI gets, nor is a copy of one.
"""

from __future__ import annotations

from sqlalchemy import ColumnElement, or_

from app.models import Event

PRIVATE = ("private", "confidential")
CALENDAR = "google_calendar"


def is_private(payload: dict | None) -> bool:
    return (payload or {}).get("visibility") in PRIVATE


def is_unread(event: Event) -> bool:
    """Whether Google hasn't told yet if the event is private."""
    return event.source == CALENDAR and (event.payload or {}).get("visibility") is None


def is_read() -> ColumnElement[bool]:
    """Not is_unread, as a condition on Event."""
    return or_(Event.source != CALENDAR, Event.payload["visibility"].astext.is_not(None))


def is_open() -> ColumnElement[bool]:
    """Neither private nor unread, as a condition on Event."""
    visibility = Event.payload["visibility"].astext
    return or_(
        Event.source != CALENDAR, visibility.is_not(None) & visibility.not_in(PRIVATE)
    )
