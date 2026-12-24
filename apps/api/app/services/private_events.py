"""Events marked private in Google: never an entry by themselves, only by a person's pick.

Andrew, 2026-12-22. ``visibility`` is kept in the event's payload as Google sends it.
"confidential" is an old spelling of "private". "default" follows the calendar's own setting,
which Google's API doesn't tell, and a payload stored before migration 0058 may have none:
neither counts as private.

Where it is asked:
- ``rules.match_event``: no rule matches a private event. That covers scans, backfills, the
  name rule and its past picks, "apply to past days" and the preview.
- ``rules.evaluate_event_against_rules``: nor its copies in other calendars.
- ``llm._generate_draft``: an automatic redraft leaves out an event that became private.
- ``rule_suggestions``: its title is not among the examples the AI gets.
"""

from __future__ import annotations

from sqlalchemy import ColumnElement, func

from app.models import Event

PRIVATE = ("private", "confidential")


def is_private(payload: dict | None) -> bool:
    return (payload or {}).get("visibility") in PRIVATE


def not_private() -> ColumnElement[bool]:
    """The same as a condition on Event."""
    return func.coalesce(Event.payload["visibility"].astext, "").not_in(PRIVATE)
