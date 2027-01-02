"""Entries that share themselves, set per rule (row 169).

A rule says what happens to the entries it makes: "draft" (keep as draft, no notices), "ask"
(today's way, and what every rule starts with) or "auto" (share automatically, 24 hours after
a photo is added). When several rules made one entry, the most careful of them counts, and a
rule that is off counts as "ask".

`states` is the one place that decides whether a draft may go out by itself, and otherwise
why it waits. The task (workers/beat_tasks.py, every 5 minutes), the pages and the bell all
go by it. No code that changes an entry has to remember the clock: the task compares the
entry with what it was when the clock started (`review_version`), and starts again.

The design: docs/superpowers/specs/2027-01-01-self-sharing-entries-design.md.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AutoCreationRule, Diary, DiaryPermission, Entry, EntrySelfShare, User
from app.services.ai_draft_jobs import ai_statuses
from app.services.draft_review import review_version
from app.services.private_events import is_private, is_unread
from app.services.read_only import read_only_diary_ids
from app.services.sharing import effective_role
from app.services.tags import people_in

Sharing = Literal["draft", "ask", "auto"]
KEEP: Sharing = "draft"
ASK: Sharing = "ask"
AUTO: Sharing = "auto"

WAIT = timedelta(hours=24)

# Why a draft of an automatic rule isn't going out. In the order they are looked at:
# "no_photo" is last, so the page asks for a photo only when a photo is all that is missing.
Reason = Literal[
    "kept",  # somebody pressed "Keep as draft", or unpublished it
    "older",  # it was made before the rule was set to share automatically
    "read_only",  # the diary is over its owner's plan, or the owner is leaving
    "private",  # one of its events is marked private in Google, or may be
    "event_gone",  # the event it was written from was moved or removed
    "nobody",  # nobody is in the diary to share with
    "tagged",  # publishing would open it to somebody outside the diary
    "writing",  # the AI is on it
    "no_story",  # no text, or only the plain list of events
    "words",  # marked "Verify before publishing"
    "suggestion",  # the AI's other version waits for an answer
    "no_photo",  # no photo that the owner or an editor put there
]


class SelfShareOut(BaseModel):
    """Whether a draft will share itself. For the diary's owner and editors only."""

    # off: no rule shares it automatically, so there is nothing to say.
    state: Literal["off", "waiting", "scheduled"] = "off"
    reason: Reason | None = None
    # None while "scheduled": the clock has not started yet for what the draft says now. It
    # does within minutes.
    shares_at: datetime | None = None
    people: int = 0


def with_sharing(options: dict, sharing: Sharing, now: datetime) -> dict:
    """A rule's options with *sharing* in them. Setting "auto" again keeps the time it became
    that: only entries made since may share themselves."""
    if sharing == AUTO and options.get("sharing") == AUTO:
        return options
    rest = {k: v for k, v in options.items() if k not in AutoCreationRule.SHARING_KEYS}
    rest["sharing"] = sharing
    if sharing == AUTO:
        rest["sharing_since"] = now.isoformat()
    return rest


def rules_say(entry: Entry) -> Sharing:
    """What the rules that made *entry* say, the most careful first. Its matches and their
    rules must be loaded."""
    if entry.creation_source != "rule" or not entry.rule_matches:
        return ASK
    said = {m.rule.sharing if m.rule.enabled else ASK for m in entry.rule_matches}
    return KEEP if KEEP in said else ASK if ASK in said else AUTO


async def states(
    db: AsyncSession, diary: Diary, entries: Sequence[Entry]
) -> dict[uuid.UUID, SelfShareOut]:
    """For each of *entries*, all in *diary* and loaded with ENTRY_LOADS."""
    found = {e.id: SelfShareOut() for e in entries}
    drafts = [e for e in entries if e.status == "draft" and rules_say(e) == AUTO]
    if not drafts:
        return found
    ids = [e.id for e in drafts]
    rows = await db.scalars(
        select(EntrySelfShare)
        .where(EntrySelfShare.entry_id.in_(ids))
        .execution_options(populate_existing=True)
    )
    clocks = {row.entry_id: row for row in rows}
    owner = await db.get_one(User, diary.owner_user_id, populate_existing=True)
    members = (
        await db.execute(
            select(DiaryPermission.user_id, DiaryPermission.role).where(
                DiaryPermission.diary_id == diary.id
            )
        )
    ).all()
    inside = {owner.id, *(m.user_id for m in members)}
    may_edit = {owner.id} | {
        m.user_id for m in members if effective_role(m.role, owner.subscription_tier) == "editor"
    }
    writing = await ai_statuses(db, ids)
    paused = owner.deleted_at is not None or diary.id in await read_only_diary_ids(
        db, owner.id, owner.subscription_tier
    )

    def waits_for(entry: Entry) -> Reason | None:
        clock = clocks.get(entry.id)
        since = [
            datetime.fromisoformat(m.rule.options["sharing_since"]) for m in entry.rule_matches
        ]
        shown = [p for p in entry.entry_photos if p.photo is not None and not p.photo.deleted_at]
        looked_at: list[tuple[Reason, bool]] = [
            ("kept", clock is not None and clock.stopped_at is not None),
            ("older", entry.created_at <= max(since)),
            ("read_only", paused),
            ("private", any(is_private(e.payload) or is_unread(e) for e in entry.events)),
            ("event_gone", not entry.events and entry.body_source == "llm"),
            ("nobody", not members),
            ("tagged", any(person.id not in inside for person in people_in(entry))),
            ("writing", entry.id in writing),
            (
                "no_story",
                not (entry.body_markdown or "").strip() or entry.body_source == "fallback",
            ),
            ("words", bool(entry.flagged_tokens)),
            ("suggestion", entry.suggested_body_markdown is not None),
            ("no_photo", not any(p.added_by_user_id in may_edit for p in shown)),
        ]
        return next((reason for reason, holds in looked_at if holds), None)

    for entry in drafts:
        reason = waits_for(entry)
        if reason is not None:
            found[entry.id] = SelfShareOut(state="waiting", reason=reason, people=len(members))
            continue
        clock = clocks.get(entry.id)
        runs = clock is not None and clock.version == review_version(entry)
        found[entry.id] = SelfShareOut(
            state="scheduled",
            shares_at=clock.shares_at if clock is not None and runs else None,
            people=len(members),
        )
    return found
