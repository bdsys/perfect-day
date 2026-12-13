"""Which past events the name rule makes drafts from: the newest few, chosen once.

Without this a new diary's first calendar scan, or a new name, makes a draft for every
matching event of the last 30 days. PlanLimits.name_rule_past_drafts says how many it may
make; rules.name_rule_may_take says what the choice allows.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import and_, func, or_, select, update

from app.models import AutoCreationRule, Diary, Entry, EntryRuleMatch, Event, User
from app.services.tier import limits_for
from app.workers.rules import NAME_RULE_DAYS, match_event
from app.workers.twins import are_twins
from app.workers.utils import db_session

if TYPE_CHECKING:
    from sqlalchemy import ColumnElement
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.workers.tasks import NameRuleRun


async def _free_spots(db: AsyncSession, rule: AutoCreationRule, now: datetime) -> int:
    """How many more past events the rule may choose; 0 once no past event is recent enough."""
    if rule.past_until is not None and rule.past_until <= now - timedelta(days=NAME_RULE_DAYS):
        return 0
    tier = (
        await db.execute(
            select(User.subscription_tier)
            .join(Diary, Diary.owner_user_id == User.id)
            .where(Diary.id == rule.diary_id)
        )
    ).scalar_one()
    return max(0, limits_for(tier).name_rule_past_drafts - len(rule.past_picks or []))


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
    since, newest first.
    """
    async with db_session() as db:
        # Row lock on the rule, and only then (below) on events: the order evaluation uses.
        rule = (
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

        chosen = rule.past_picks or []
        boundary = rule.past_until or now
        over = func.coalesce(Event.ends_at, Event.occurred_at)
        usable: ColumnElement[bool] = Event.entry_id.is_(None)
        if first:
            drafted = select(EntryRuleMatch.entry_id).where(EntryRuleMatch.rule_id == rule.id)
            usable = or_(usable, Event.entry_id.in_(drafted))
        else:
            usable = and_(usable, Event.created_at > boundary)
        candidates = await db.execute(
            select(Event)
            .where(
                Event.diary_id == diary_id,
                over >= now - timedelta(days=NAME_RULE_DAYS),
                over <= boundary,
                usable,
            )
            .order_by(
                Event.occurred_at.desc().nulls_last(),
                Event.ends_at.desc().nulls_last(),
                Event.id,
            )
        )
        rows = list(candidates.scalars())
        # A happening counts once (row 101): a copy of one already chosen goes with it and
        # takes no spot, and one whose copy is already in the diary takes none either.
        in_diary = await _in_diary(db, diary_id, {e.occurred_at for e in rows})
        taken = [*in_diary, *(e for e in rows if str(e.id) in chosen)]
        picks: list[uuid.UUID] = []
        counted = 0
        for event in rows:
            if str(event.id) in chosen or not match_event(rule.condition, event.payload or {}):
                continue
            copies = [other for other in taken if are_twins(event, other)]
            if any(other.id in picks for other in copies):
                picks.append(event.id)  # goes with the copy chosen now; no spot
                continue
            if any(not _same_entry(event, other) for other in copies):
                continue  # its copy is in the diary already, or was chosen before
            if counted == free:
                continue  # a later copy of a chosen one still goes with it
            picks.append(event.id)
            taken.append(event)
            counted += 1

        if first:
            if not picks and not synced:
                return
            rule.past_until = now
        rule.past_picks = [*chosen, *(str(event_id) for event_id in picks)]
        # Not checked any more, so any sweep makes the drafts if this process stops here.
        await db.execute(
            update(Event)
            .where(Event.id.in_(picks), Event.entry_id.is_(None))
            .values(rules_evaluated_at=None)
            .execution_options(synchronize_session=False)
        )


def _same_entry(a: Event, b: Event) -> bool:
    """Both on one entry: a draft this rule made before, with its copies on it."""
    return a.entry_id is not None and a.entry_id == b.entry_id


async def _in_diary(db: AsyncSession, diary_id: uuid.UUID, starts: set) -> list[Event]:
    """Events of the diary starting at one of *starts* that are on a live entry."""
    starts.discard(None)
    if not starts:
        return []
    return list(
        (
            await db.execute(
                select(Event)
                .join(Entry, Entry.id == Event.entry_id)
                .where(
                    Event.diary_id == diary_id,
                    Event.occurred_at.in_(starts),
                    Entry.deleted_at.is_(None),
                )
            )
        ).scalars()
    )


async def run_past_picks(diary_id: uuid.UUID) -> NameRuleRun:
    """Run the rules on the chosen events that have not been checked since.

    In the diary's order. An event it fails on is logged and skipped; the next scan's sweep
    tries it again.
    """
    import app.workers.tasks as tasks

    async with db_session() as db:
        picks = (
            await db.execute(
                select(AutoCreationRule.past_picks).where(
                    AutoCreationRule.diary_id == diary_id,
                    AutoCreationRule.source == "auto_name",
                )
            )
        ).scalar_one_or_none()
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
