"""Which past events a rule makes drafts from: the newest few, chosen once.

Without this a new diary's first calendar scan, a new name, or a calendar ticked later (row
76) makes a draft for every matching event of the last 30 days.
PlanLimits.name_rule_past_drafts says how many it may make; rules.may_take says what the
choice allows. A rule the owner wrote has this limit for a calendar ticked later only.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import and_, exists, func, or_, select, update

from app.models import AutoCreationRule, Diary, DiaryCalendarFilter, EntryRuleMatch, Event, User
from app.services import erasing
from app.services.calendar_choice import turned_on
from app.services.private_events import is_private, is_unread
from app.services.tier import limits_for
from app.workers.calendar_sync import DEFAULT_SCAN_PAST_DAYS
from app.workers.rules import NAME_RULE_DAYS, match_event
from app.workers.twins import are_twins, collapse
from app.workers.tz_utils import google_event_to_entry_date
from app.workers.utils import db_session

if TYPE_CHECKING:
    from collections.abc import Callable, Hashable

    from sqlalchemy import ColumnElement
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.workers.tasks import NameRuleRun


async def _free_spots(db: AsyncSession, rule: AutoCreationRule, now: datetime) -> int:
    """How many more past events the rule may choose; 0 once no past event is recent enough."""
    if rule.past_until is not None and rule.past_until <= now - timedelta(days=NAME_RULE_DAYS):
        return 0
    return await _spots_left(db, rule, rule.past_picks or [])


async def _spots_left(db: AsyncSession, rule: AutoCreationRule, chosen: list[str]) -> int:
    """The plan's number of past events, less the happenings in *chosen*."""
    tier = (
        await db.execute(
            select(User.subscription_tier)
            .join(Diary, Diary.owner_user_id == User.id)
            .where(Diary.id == rule.diary_id)
        )
    ).scalar_one()
    picks = [uuid.UUID(pick) for pick in chosen]
    # Copies chosen together used one spot (row 101). One no longer stored keeps its spot.
    stored = list((await db.execute(select(Event).where(Event.id.in_(picks)))).scalars())
    used = len(picks) - len(stored) + len(collapse(stored))
    return max(0, limits_for(tier).name_rule_past_drafts - used)


async def name_rule_waiting(diary_id: uuid.UUID) -> bool:
    """True when the diary's name rule may still choose past events."""
    async with db_session() as db:
        rule = (
            await db.execute(
                select(AutoCreationRule).where(
                    AutoCreationRule.diary_id == diary_id, AutoCreationRule.source == "auto_name"
                )
            )
        ).scalar_one_or_none()
        if rule is None:
            return False
        return rule.past_until is None or await _free_spots(db, rule, datetime.now(tz=UTC)) > 0


async def pick_past_matches(diary_id: uuid.UUID, *, synced: bool) -> None:
    """Choose the past events the name rule may use, or fill spots left free before.

    Call it when the diary's stored events have had their rules run: an event another rule
    took uses no spot. *synced* says the calendar was just read. When it was not, nothing is
    chosen unless there is a match to choose, so a failed first scan is not the choice.

    The first choice is the newest matches, with those this rule drafted before (the owner
    went back to an earlier name) among them. A spot left free goes to a past event stored
    since, newest first. A calendar ticked later has a choice of its own
    (pick_from_new_calendars), so its past events never take a spot left free here.
    """
    async with db_session() as db:
        rule = await _locked_rule(db, diary_id)
        if rule is None:
            return

        now = datetime.now(tz=UTC)
        first = rule.past_until is None
        if not rule.enabled:
            if first and synced:
                # Turned on later, it makes drafts from what happens after that.
                rule.past_until, rule.past_picks = now, []
            return
        free = await _free_spots(db, rule, now)
        if free == 0:
            return

        boundary = rule.past_until or now
        usable: ColumnElement[bool] = Event.entry_id.is_(None)
        if first:
            drafted = select(EntryRuleMatch.entry_id).where(EntryRuleMatch.rule_id == rule.id)
            usable = or_(usable, Event.entry_id.in_(drafted))
        else:
            usable = and_(usable, Event.created_at > boundary, ~_has_own_choice())
        picks = await _newest_matches(db, rule, usable, until=boundary, free=free)
        if first:
            if not picks and not synced:
                return
            rule.past_until = now
        await _add_picks(db, rule, picks)


async def pick_from_new_calendars(diary_id: uuid.UUID, calendar_ids: frozenset[str]) -> None:
    """Choose which past events of calendars the owner has just ticked the name rule may use.

    *calendar_ids* were read to the end by this scan, and their events have had the rules run.
    The newest matches of all of them together, inside the plan's number for the last 30 days
    of events counted over every calendar: a diary that has used it up gets no more drafts of
    the past. After this their events are like any other's. With no name rule, or one that is
    off or has not chosen at all yet, there is nothing to choose; a later look-back sees them.
    """
    if not calendar_ids:
        return
    async with db_session() as db:
        rule = await _locked_rule(db, diary_id)
        calendars = await _new_calendars(db, diary_id, calendar_ids)
        if not calendars:
            return
        now = datetime.now(tz=UTC)
        if rule is not None and rule.enabled and rule.past_until is not None:
            recent = await db.execute(
                select(Event.id).where(
                    Event.id.in_([uuid.UUID(pick) for pick in rule.past_picks or []]),
                    func.coalesce(Event.ends_at, Event.occurred_at)
                    >= now - timedelta(days=NAME_RULE_DAYS),
                )
            )
            free = await _spots_left(db, rule, [str(event_id) for event_id in recent.scalars()])
            usable = and_(
                Event.entry_id.is_(None),
                Event.calendar_id.in_([c.google_calendar_id for c in calendars]),
            )
            picks = await _newest_matches(db, rule, usable, until=now, free=free)
            await _add_picks(db, rule, picks)
        for calendar in calendars:
            calendar.choose_past = False
            calendar.past_until = now


async def _new_calendars(
    db: AsyncSession, diary_id: uuid.UUID, calendar_ids: frozenset[str]
) -> list[DiaryCalendarFilter]:
    """Those of *calendar_ids* whose past waits for its choice, locked."""
    result = await db.execute(
        select(DiaryCalendarFilter)
        .where(
            DiaryCalendarFilter.diary_id == diary_id,
            DiaryCalendarFilter.google_calendar_id.in_(calendar_ids),
            DiaryCalendarFilter.enabled.is_(True),
            DiaryCalendarFilter.choose_past.is_(True),
        )
        .order_by(DiaryCalendarFilter.id)
        .with_for_update()
    )
    return list(result.scalars())


async def pick_for_own_rules(diary_id: uuid.UUID, calendar_ids: frozenset[str]) -> None:
    """Choose which past events of calendars just ticked the rules the owner wrote may use.

    For each rule and each calendar, the newest that make as many drafts as the plan's number
    (Andrew, 2026-12-24: a weekly event must not make a draft for every week of the past).
    "Apply to past days" on the rule still takes them all. What the rule had chosen from that
    calendar before counts, so ticking it again and again adds none.

    Call it before pick_from_new_calendars, which ends the calendars' wait, and run the picks
    in between.
    """
    if not calendar_ids:
        return
    async with db_session() as db:
        found = await db.execute(
            select(AutoCreationRule)
            .join(Diary, Diary.id == AutoCreationRule.diary_id)
            .where(
                AutoCreationRule.diary_id == diary_id,
                AutoCreationRule.source != "auto_name",
                AutoCreationRule.enabled.is_(True),
                Diary.deleted_at.is_(None),
            )
            .order_by(AutoCreationRule.created_at, AutoCreationRule.id)
            .with_for_update(key_share=True, of=AutoCreationRule)
        )
        rules = list(found.scalars())
        calendars = await _new_calendars(db, diary_id, calendar_ids) if rules else []
        if not calendars:
            return
        tier, tz = (
            await db.execute(
                select(User.subscription_tier, Diary.timezone)
                .join(Diary, Diary.owner_user_id == User.id)
                .where(Diary.id == diary_id)
            )
        ).one()
        limit = limits_for(tier).name_rule_past_drafts
        now = datetime.now(tz=UTC)
        for rule in rules:
            draft_of = _draft_of(rule, tz)
            for calendar in calendars:
                here = Event.calendar_id == calendar.google_calendar_id
                before = await db.execute(
                    select(Event).where(
                        Event.id.in_([uuid.UUID(pick) for pick in rule.past_picks or []]),
                        func.coalesce(Event.ends_at, Event.occurred_at)
                        >= now - timedelta(days=DEFAULT_SCAN_PAST_DAYS),
                        here,
                    )
                )
                drafts = {draft_of(event) for event in collapse(list(before.scalars()))}
                picks = await _newest_matches(
                    db,
                    rule,
                    and_(Event.entry_id.is_(None), here),
                    until=now,
                    free=limit - len(drafts),
                    days=DEFAULT_SCAN_PAST_DAYS,
                    draft_of=draft_of,
                    drafts=drafts,
                )
                if picks:
                    rule.past_until = now
                    await _add_picks(db, rule, picks)


def _draft_of(rule: AutoCreationRule, tz: str) -> Callable[[Event], Hashable]:
    """What tells apart the drafts *rule* makes: its events with the same answer share one
    (rules._entry_for_event)."""
    options = rule.options or {}

    def draft_of(event: Event) -> Hashable:
        payload = event.payload or {}
        series = payload.get("recurringEventId")
        if options.get("recurring") == "per_series" and series:
            return series
        if options.get("multi_day") == "spanning":
            times = {"start": payload.get("start", {}), "end": payload.get("end", {})}
            return google_event_to_entry_date(times, tz)
        return event.id

    return draft_of


async def _locked_rule(db: AsyncSession, diary_id: uuid.UUID) -> AutoCreationRule | None:
    """The diary's name rule, locked before any event is: the order evaluation uses."""
    return (
        await db.execute(
            select(AutoCreationRule)
            .join(Diary, Diary.id == AutoCreationRule.diary_id)
            .where(
                AutoCreationRule.diary_id == diary_id,
                AutoCreationRule.source == "auto_name",
                Diary.deleted_at.is_(None),
            )
            .with_for_update(key_share=True, of=AutoCreationRule)
        )
    ).scalar_one_or_none()


def _has_own_choice() -> ColumnElement[bool]:
    """The event's calendar was ticked after the diary's first scan (row 76)."""
    return exists().where(
        DiaryCalendarFilter.diary_id == Event.diary_id,
        DiaryCalendarFilter.google_calendar_id == Event.calendar_id,
        or_(DiaryCalendarFilter.choose_past.is_(True), DiaryCalendarFilter.past_until.is_not(None)),
    )


async def _newest_matches(
    db: AsyncSession,
    rule: AutoCreationRule,
    usable: ColumnElement[bool],
    *,
    until: datetime,
    free: int,
    days: int = NAME_RULE_DAYS,
    draft_of: Callable[[Event], Hashable] = lambda event: event.id,
    drafts: set[Hashable] | None = None,
) -> list[uuid.UUID]:
    """The newest events the rule matches that make at most *free* more drafts.

    Of the last *days* days, over by *until*, with their copies. Events with the same
    *draft_of* share a draft; *drafts* are those there already, which are free to join.
    """
    drafts = set(drafts or ())
    if free <= 0 and not drafts:
        return []
    chosen = rule.past_picks or []
    over = func.coalesce(Event.ends_at, Event.occurred_at)
    candidates = await db.execute(
        select(Event)
        .where(
            Event.diary_id == rule.diary_id,
            over >= datetime.now(tz=UTC) - timedelta(days=days),
            over <= until,
            usable,
            turned_on(),
        )
        .order_by(
            Event.occurred_at.desc().nulls_last(),
            Event.ends_at.desc().nulls_last(),
            Event.id,
        )
    )
    rows = list(candidates.scalars())
    # One whose entry was erased from the trash makes nothing, so it takes no spot.
    erased = await erasing.erased_ids(db, rule.diary_id, rows)
    rows = [event for event in rows if event.id not in erased]
    # A happening counts once (row 101). A copy of one chosen now goes with it and takes no
    # spot. A copy on no entry takes none either when its twin was chosen before, or is on
    # an entry: it joins that one, or makes nothing when the entry is in the trash.
    settled = [
        *await _on_entries(db, rule.diary_id, {e.occurred_at for e in rows}),
        *(e for e in rows if str(e.id) in chosen),
    ]
    held_back = [e for e in rows if is_private(e.payload) or is_unread(e)]
    picks: list[uuid.UUID] = []
    picked: list[Event] = []
    counted = 0
    for event in rows:
        if str(event.id) in chosen or not match_event(rule.condition, event.payload or {}):
            continue
        if is_unread(event) or any(are_twins(event, other) for other in held_back):
            continue  # it would make nothing, so it takes no spot
        draft = draft_of(event)
        if draft not in drafts and not any(are_twins(event, other) for other in picked):
            if event.entry_id is None and any(are_twins(event, other) for other in settled):
                continue
            if counted >= free:
                continue  # a later copy of a chosen one still goes with it
            counted += 1
        drafts.add(draft)
        picks.append(event.id)
        picked.append(event)
    return picks


async def _add_picks(db: AsyncSession, rule: AutoCreationRule, picks: list[uuid.UUID]) -> None:
    rule.past_picks = [*(rule.past_picks or []), *(str(event_id) for event_id in picks)]
    # Not checked any more, so any sweep makes the drafts if this process stops here.
    await db.execute(
        update(Event)
        .where(Event.id.in_(picks), Event.entry_id.is_(None))
        .values(rules_evaluated_at=None)
        .execution_options(synchronize_session=False)
    )


async def _on_entries(db: AsyncSession, diary_id: uuid.UUID, starts: set) -> list[Event]:
    """Events of the diary starting at one of *starts* that are on an entry, trashed or not."""
    starts.discard(None)
    if not starts:
        return []
    result = await db.execute(
        select(Event).where(
            Event.diary_id == diary_id,
            Event.occurred_at.in_(starts),
            Event.entry_id.is_not(None),
        )
    )
    return list(result.scalars())


async def run_past_picks(diary_id: uuid.UUID) -> NameRuleRun:
    """Run the rules on the chosen events that have not been checked since.

    In the diary's order. An event it fails on is logged and skipped; the next scan's sweep
    tries it again.
    """
    import app.workers.tasks as tasks

    async with db_session() as db:
        chosen = (
            await db.execute(
                select(AutoCreationRule.past_picks).where(
                    AutoCreationRule.diary_id == diary_id,
                    AutoCreationRule.past_picks.is_not(None),
                )
            )
        ).scalars()
        picks = [pick for of_a_rule in chosen for pick in of_a_rule or []]
        if not picks:
            return tasks.NameRuleRun(set(), set())
        started = (await db.execute(select(func.now()))).scalar_one()
        result = await db.execute(
            select(Event.id)
            .where(
                Event.id.in_([uuid.UUID(pick) for pick in picks]),
                Event.entry_id.is_(None),
                Event.rules_evaluated_at.is_(None),
            )
            .order_by(await tasks._event_order(db, diary_id), Event.id)
        )
        event_ids = result.scalars().all()

    made, failed = await tasks._evaluate_events(
        diary_id,
        [(event_id, {}) for event_id in event_ids],
        started,
        failure_log="name_rule_event_failed",
    )
    return tasks.NameRuleRun(made, failed)
