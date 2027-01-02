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

import hashlib
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import (
    ColumnElement,
    DateTime,
    Select,
    and_,
    cast,
    exists,
    func,
    literal,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AutoCreationRule,
    Diary,
    DiaryPermission,
    Entry,
    EntryPhoto,
    EntryRuleMatch,
    EntrySelfShare,
    User,
)
from app.services.ai_draft_jobs import ai_statuses
from app.services.draft_review import ENTRY_LOADS, finish_draft, review_version
from app.services.entry_access import PUBLISHED
from app.services.private_events import is_private, is_unread
from app.services.read_only import read_only_diary_ids
from app.services.sharing import effective_role, may_edit_diary
from app.services.tags import people_in
from app.workers.twins import are_twins, held_back_copies

Sharing = Literal["draft", "ask", "auto"]
KEEP: Sharing = "draft"
ASK: Sharing = "ask"
AUTO: Sharing = "auto"

WAIT = timedelta(hours=24)
# This long after its time it isn't shared any more but gets a new day: the server was off, or
# an older release ran, and nobody could see the banner or stop it.
TOO_LATE = timedelta(hours=1)

# Why a draft of an automatic rule isn't going out. In the order they are looked at:
# "no_photo" is last, so the page asks for a photo only when a photo is all that is missing.
Reason = Literal[
    "kept",  # somebody pressed "Keep as draft", or unpublished it
    "older",  # it was made before the rule was set to share automatically
    "read_only",  # the diary is over its owner's plan, or the owner is leaving
    "private",  # one of its events is marked private in Google, or may be
    "event_gone",  # the event it was written from was moved or removed
    "nobody",  # nobody is in the diary to share with
    "before_people",  # its photos are from before anybody else was in the diary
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
            select(DiaryPermission.user_id, DiaryPermission.role, DiaryPermission.created_at).where(
                DiaryPermission.diary_id == diary.id
            )
        )
    ).all()
    inside = {owner.id, *(m.user_id for m in members)}
    may_edit = {owner.id} | {
        m.user_id for m in members if effective_role(m.role, owner.subscription_tier) == "editor"
    }
    first_joined = min((m.created_at for m in members), default=None)
    writing = await ai_statuses(db, ids)
    # Also a copy of the event in the other parent's calendar, which is not on the entry.
    private = await held_back_copies(db, [event for e in drafts for event in e.events])
    paused = owner.deleted_at is not None or diary.id in await read_only_diary_ids(
        db, owner.id, owner.subscription_tier
    )

    def waits_for(entry: Entry) -> Reason | None:
        clock = clocks.get(entry.id)
        since = [
            datetime.fromisoformat(m.rule.options["sharing_since"]) for m in entry.rule_matches
        ]
        photos = [
            p
            for p in entry.entry_photos
            if p.photo is not None and not p.photo.deleted_at and p.added_by_user_id in may_edit
        ]
        looked_at: list[tuple[Reason, bool]] = [
            ("kept", clock is not None and clock.stopped_at is not None),
            ("older", entry.created_at <= max(since)),
            ("read_only", paused),
            (
                "private",
                any(is_private(e.payload) or is_unread(e) for e in entry.events)
                or any(are_twins(copy, e) for copy in private for e in entry.events),
            ),
            ("event_gone", not entry.events and entry.body_source == "llm"),
            ("nobody", not members),
            (
                "before_people",
                # Months of drafts must not all go out the day after the first one joins.
                bool(photos)
                and not any(
                    p.added_at and first_joined and p.added_at > first_joined for p in photos
                ),
            ),
            ("tagged", any(person.id not in inside for person in people_in(entry))),
            ("writing", entry.id in writing),
            (
                "no_story",
                not (entry.body_markdown or "").strip() or entry.body_source == "fallback",
            ),
            ("words", bool(entry.flagged_tokens)),
            ("suggestion", entry.suggested_body_markdown is not None),
            ("no_photo", not photos),
        ]
        return next((reason for reason, holds in looked_at if holds), None)

    for entry in drafts:
        reason = waits_for(entry)
        if reason is not None:
            found[entry.id] = SelfShareOut(state="waiting", reason=reason, people=len(members))
            continue
        clock = clocks.get(entry.id)
        runs = clock is not None and clock.version == _version(entry)
        found[entry.id] = SelfShareOut(
            state="scheduled",
            shares_at=clock.shares_at if clock is not None and runs else None,
            people=len(members),
        )
    return found


def _version(entry: Entry) -> str:
    """What the clock runs for: the draft as it reads, and the events it is about."""
    events = hashlib.sha256(" ".join(sorted(str(e.id) for e in entry.events)).encode())
    return f"{review_version(entry)}:{events.hexdigest()[:16]}"


class RunningOut(BaseModel):
    """A draft that is about to share itself."""

    entry_id: uuid.UUID
    title: str | None
    diary_id: uuid.UUID
    diary_name: str
    shares_at: datetime | None  # None: a photo was added within the last minutes
    people: int


async def running(db: AsyncSession, user_id: uuid.UUID) -> list[RunningOut]:
    """Every draft that is about to share itself in the diaries the person may edit, the
    soonest first."""
    ids = await looks_due(db, may_edit_diary(user_id))
    if not ids:
        return []
    rows = await db.execute(
        select(Entry, Diary)
        .join(Diary, Diary.id == Entry.diary_id)
        .options(*ENTRY_LOADS)
        .where(Entry.id.in_(ids), Entry.deleted_at.is_(None), Diary.deleted_at.is_(None))
    )
    by_diary: dict[uuid.UUID, tuple[Diary, list[Entry]]] = {}
    for entry, diary in rows.all():
        by_diary.setdefault(diary.id, (diary, []))[1].append(entry)
    found = []
    for diary, entries in by_diary.values():
        now_is = await states(db, diary, entries)
        found += [
            RunningOut(
                entry_id=e.id,
                title=e.title,
                diary_id=diary.id,
                diary_name=diary.name,
                shares_at=now_is[e.id].shares_at,
                people=now_is[e.id].people,
            )
            for e in entries
            if now_is[e.id].state == "scheduled"
        ]
    far = datetime.max.replace(tzinfo=UTC)
    return sorted(found, key=lambda r: (r.shares_at or far, r.entry_id))


# ---------------------------------------------------------------------------
# The clock. Only the task starts, clears or finishes one; people can only stop it.
# ---------------------------------------------------------------------------


async def looks_due(db: AsyncSession, *which: ColumnElement[bool]) -> list[uuid.UUID]:
    """The drafts `look_at` may have something to do for: a cheap first look. Those with a
    running clock, also in the trash, and those an automatic rule made that have a photo.
    *which*: about Diary, to look at some diaries only."""
    made_since = exists().where(
        EntryRuleMatch.entry_id == Entry.id,
        AutoCreationRule.id == EntryRuleMatch.rule_id,
        AutoCreationRule.enabled,
        AutoCreationRule.options["sharing"].astext == AUTO,
        cast(AutoCreationRule.options["sharing_since"].astext, DateTime(timezone=True))
        < Entry.created_at,
    )
    rows = await db.scalars(
        select(Entry.id)
        .join(Diary, Diary.id == Entry.diary_id)
        .outerjoin(EntrySelfShare, EntrySelfShare.entry_id == Entry.id)
        .where(
            *which,
            Entry.status == "draft",
            EntrySelfShare.stopped_at.is_(None),
            or_(
                EntrySelfShare.shares_at.is_not(None),
                and_(
                    Entry.deleted_at.is_(None),
                    Diary.deleted_at.is_(None),
                    made_since,
                    exists().where(EntryPhoto.entry_id == Entry.id),
                ),
            ),
        )
        .order_by(EntrySelfShare.shares_at, Entry.id)
    )
    return list(rows)


async def look_at(
    db: AsyncSession, entry_id: uuid.UUID, now: datetime | None = None
) -> Literal["started", "cleared", "shared"] | None:
    """Start, clear or finish one draft's clock. The caller commits. What it did, or None."""
    # Whoever edits, stops, publishes or deletes it holds this row too: they come first, and
    # are seen below, or they find the entry shared.
    await db.execute(select(Entry.id).where(Entry.id == entry_id).with_for_update(key_share=True))
    # Likewise an owner saving one of its rules.
    await db.execute(
        select(AutoCreationRule.id)
        .join(EntryRuleMatch, EntryRuleMatch.rule_id == AutoCreationRule.id)
        .where(EntryRuleMatch.entry_id == entry_id)
        .order_by(AutoCreationRule.id)
        .with_for_update(read=True, of=AutoCreationRule)
    )
    now = now or datetime.now(UTC)
    entry = await db.scalar(
        select(Entry)
        .options(*ENTRY_LOADS)
        .where(Entry.id == entry_id)
        .execution_options(populate_existing=True)
    )
    if entry is None or entry.status != "draft":
        return None
    diary = await db.get_one(Diary, entry.diary_id, populate_existing=True)
    clock = await db.get(EntrySelfShare, entry_id, populate_existing=True)
    state = SelfShareOut()
    if entry.deleted_at is None and diary.deleted_at is None:
        state = (await states(db, diary, [entry]))[entry_id]

    if state.state != "scheduled":
        if clock is None or clock.shares_at is None:
            return None
        clock.version = clock.shares_at = clock.started_at = clock.emailed_at = None
        return "cleared"
    if clock is None:
        clock = EntrySelfShare(entry_id=entry_id)
        db.add(clock)
    if state.shares_at is None:
        # The first time, or it changed: always a full 24 hours from here.
        clock.started_at = clock.started_at or now
        clock.version, clock.shares_at = _version(entry), now + WAIT
        return "started"
    if state.shares_at > now:
        return None
    if now - state.shares_at > TOO_LATE:
        clock.started_at, clock.shares_at, clock.emailed_at = now, now + WAIT, None
        return "started"
    finish_draft(entry, PUBLISHED, None, now)
    clock.shares_at = None
    clock.shared_at, clock.shared_with = now, state.people
    return "shared"


async def forget(db: AsyncSession, entry_id: uuid.UUID) -> None:
    """A person published it, or took it out of the trash: no clock is left that could run
    out later. The caller holds the entry's row."""
    await db.execute(
        update(EntrySelfShare)
        .where(EntrySelfShare.entry_id == entry_id)
        .values(version=None, shares_at=None, started_at=None, emailed_at=None)
    )


async def stop(db: AsyncSession, entry_id: uuid.UUID, by: uuid.UUID, now: datetime) -> None:
    """The entry never shares itself, whatever happens to it. The caller holds its row."""
    await _stopped(db, select(literal(entry_id), literal(now), literal(by)))


async def stop_all(db: AsyncSession, now: datetime) -> None:
    """After a restore from a backup: "Keep as draft" pressed since that night is lost, so
    every draft a rule made asks instead, whether its clock was running or not. So does every
    automatic rule, which may have been turned off since."""
    await _stopped(
        db,
        select(Entry.id, literal(now), literal(None)).where(
            Entry.status == "draft", Entry.creation_source == "rule"
        ),
    )
    automatic = select(AutoCreationRule).where(AutoCreationRule.options["sharing"].astext == AUTO)
    for rule in await db.scalars(automatic):
        rule.options = with_sharing(rule.options, ASK, now)


async def _stopped(db: AsyncSession, rows: Select) -> None:
    add = insert(EntrySelfShare).from_select(["entry_id", "stopped_at", "stopped_by_user_id"], rows)
    await db.execute(
        add.on_conflict_do_update(
            index_elements=[EntrySelfShare.entry_id],
            set_={
                "stopped_at": func.coalesce(EntrySelfShare.stopped_at, add.excluded.stopped_at),
                "stopped_by_user_id": func.coalesce(
                    EntrySelfShare.stopped_by_user_id, add.excluded.stopped_by_user_id
                ),
                "version": None,
                "shares_at": None,
                "started_at": None,
                "emailed_at": None,
            },
        )
    )
