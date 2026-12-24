"""Rule engine: condition tree matcher + rules evaluator."""

from __future__ import annotations

import unicodedata
import uuid
from datetime import UTC, datetime, timedelta
from datetime import date as _date

import structlog
from sqlalchemy import ColumnElement, and_, exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AutoCreationRule,
    Diary,
    DiaryCalendarFilter,
    Entry,
    EntryRuleMatch,
    Event,
    RuleSeriesClaim,
)
from app.services import erasing
from app.services.private_events import is_private, is_unread
from app.services.read_only import is_diary_read_only
from app.workers.tz_utils import google_event_to_entry_date

log = structlog.get_logger()

# The name rule doesn't match an event that ended longer ago than this.
NAME_RULE_DAYS = 30


def match_event(condition: dict, payload: dict) -> bool:
    """Recursively evaluate a condition tree against an event payload.

    Empty groups → False. Empty leaf value → False. An event marked private in Google
    matches nothing: only a person's pick makes an entry from it.
    """
    if is_private(payload):
        return False
    op = condition.get("op")

    if op in ("AND", "OR"):
        children = condition.get("children") or []
        if not children:
            return False
        if op == "AND":
            return all(match_event(child, payload) for child in children)
        return any(match_event(child, payload) for child in children)

    # Leaf node. ``case_sensitive`` is ignored: matching never depends on case.
    field = condition.get("field", "")
    leaf_op = condition.get("op", "contains")
    value = tidy(str(condition.get("value") or ""))

    if not value:
        return False

    if field == "attendee_email":
        attendees = payload.get("attendees") or []
        emails = [str(a.get("email", "")) for a in attendees if isinstance(a, dict)]
        return _match_any(emails, leaf_op, value)

    field_map = {
        "title": "summary",
        "description": "description",
        "location": "location",
    }
    payload_key = field_map.get(field, field)
    field_value = str(payload.get(payload_key) or "")
    return _match_string(field_value, leaf_op, value)


def tidy(text: str) -> str:
    """Trim, make each run of whitespace one space, and normalise Unicode (NFC)."""
    return " ".join(unicodedata.normalize("NFC", text).split())


# Apostrophes people and phones type for the same thing (row 77): all compare as "'".
_APOSTROPHES = str.maketrans(dict.fromkeys("\u2019\u2018\u201b\u02bc\uff07`\u00b4", "'"))


def fold(text: str) -> str:
    """Text as rules compare it: tidied, case-folded, and with one kind of apostrophe."""
    # Turkish capital İ case-folds to "i" plus a combining dot: compare it as "i".
    return tidy(text).casefold().replace("i\u0307", "i").translate(_APOSTROPHES)


def same_as(condition: dict, leaf: dict) -> bool:
    """Whether a rule's condition is just *leaf*, whatever its capitals, spacing and groups."""
    while condition.get("op") in ("AND", "OR"):
        children = condition.get("children") or []
        if len(children) != 1:
            return False
        condition = children[0]
    return (condition.get("field"), condition.get("op")) == (leaf["field"], leaf["op"]) and fold(
        str(condition.get("value") or "")
    ) == fold(leaf["value"])


# Scripts that put no spaces between words (row 77): a name in one matches anywhere.
_WITHOUT_SPACES = (
    "CJK UNIFIED IDEOGRAPH",
    "CJK COMPATIBILITY IDEOGRAPH",
    "IDEOGRAPHIC ITERATION MARK",  # 々, as in 佐々木
    "IDEOGRAPHIC CLOSING MARK",  # 〆
    "HIRAGANA",
    "KATAKANA",
    "HALFWIDTH KATAKANA",
    "THAI",
    "LAO",
    "KHMER",
    "MYANMAR",
)


# Marks that make an emoji: text/emoji presentation selectors and the keycap.
_EMOJI_MARKS = frozenset("\ufe0e\ufe0f\u20e3")


def _is_mark(ch: str) -> bool:
    return unicodedata.category(ch).startswith("M")


def _word_char(text: str, i: int) -> bool:
    """Whether text[i] is part of a word: a letter, digit or underscore, as `\\w`, or a
    combining mark on one. A mark on anything else (an emoji's variation selector, a
    keycap) is not."""
    while 0 <= i < len(text) and _is_mark(text[i]):
        if text[i] in _EMOJI_MARKS:
            return False  # "1️⃣" is an emoji, not the digit 1
        i -= 1
    return 0 <= i < len(text) and (text[i].isalnum() or text[i] == "_")


def _without_spaces(value: str) -> bool:
    """Whether every letter of *value* is in a script written without spaces."""
    letters = [ch for ch in value if ch.isalpha()]
    return bool(letters) and all(
        unicodedata.name(ch, "").startswith(_WITHOUT_SPACES) for ch in letters
    )


def _contains_word(field_value: str, value: str) -> bool:
    """*value* in *field_value* with no word character joined on either side."""
    if _without_spaces(value):
        return value in field_value
    at = field_value.find(value)
    while at != -1:
        end = at + len(value)
        joined_before = at > 0 and _word_char(field_value, at - 1)
        joined_after = end < len(field_value) and _word_char(field_value, end)
        if not joined_before and not joined_after:
            return True
        at = field_value.find(value, at + 1)
    return False


def _match_string(field_value: str, op: str, value: str) -> bool:
    field_value = fold(field_value)
    value = fold(value)
    if not value:
        return False
    if op == "contains":
        return value in field_value
    if op == "contains_word":
        return _contains_word(field_value, value)
    if op == "equals":
        return field_value == value
    if op == "not_contains":
        return value not in field_value
    return False


def _match_any(values: list[str], op: str, value: str) -> bool:
    if op == "not_contains":
        return all(_match_string(v, op, value) for v in values)
    return any(_match_string(v, op, value) for v in values)


# ---------------------------------------------------------------------------
# Rules evaluator
# ---------------------------------------------------------------------------


async def oldest_first(db: AsyncSession, diary_id: uuid.UUID) -> bool:
    """The order a diary's events are handled in: True for oldest first, else newest first.

    Newest first gives a plan's monthly AI drafts to the newest events. But an
    entry for a whole series takes its date from the first event handled, so a
    diary with such a rule turned on starts with the oldest.
    """
    return (
        await db.execute(
            select(
                exists().where(
                    AutoCreationRule.diary_id == diary_id,
                    AutoCreationRule.enabled.is_(True),
                    AutoCreationRule.options["recurring"].astext == "per_series",
                )
            )
        )
    ).scalar_one()


def _past_name_limit(event: Event, now: datetime) -> bool:
    """True when the event ended (with no end: started) too long ago for the name rule."""
    over = event.ends_at or event.occurred_at
    return over is not None and over < now - timedelta(days=NAME_RULE_DAYS)


def name_rule_may_take(
    rule: AutoCreationRule,
    event: Event,
    now: datetime,
    calendar: DiaryCalendarFilter | None = None,
) -> bool:
    """True when the name rule may make an entry from this event, which is over.

    A pick, always. Any other event only if it ended (with no end: started) in the last
    NAME_RULE_DAYS and after the rule chose its picks. One with no time at all, always.
    *calendar* is the event's row, if it has one: a calendar chosen later has a choice of its
    own, and nothing of it is taken until that is made (row 76).
    """
    if str(event.id) in (rule.past_picks or []):
        return True
    over = event.ends_at or event.occurred_at
    if over is None:
        return True
    if _past_name_limit(event, now):
        return False
    if rule.past_until is None or over <= rule.past_until:
        return False
    return not _in_a_new_calendars_past(event, calendar)


def _in_a_new_calendars_past(event: Event, calendar: DiaryCalendarFilter | None) -> bool:
    """The event was over when its calendar, *calendar* if it has a row, was ticked (row 76)."""
    over = event.ends_at or event.occurred_at
    if calendar is None or over is None:
        return False
    return calendar.choose_past or (calendar.past_until is not None and over <= calendar.past_until)


def may_take(
    rule: AutoCreationRule, event: Event, now: datetime, calendar: DiaryCalendarFilter | None
) -> bool:
    """True when *rule* may make an entry from this event, which is over.

    A rule the owner wrote takes any, but for the past of a calendar ticked later: of that
    only what was chosen for it (name_picks.pick_for_own_rules; Andrew, 2026-12-24).
    """
    if rule.source == "auto_name":
        return name_rule_may_take(rule, event, now, calendar)
    return str(event.id) in (rule.past_picks or []) or not _in_a_new_calendars_past(event, calendar)


async def evaluate_event_against_rules(
    event_id: str,
    diary_id: str,
    db: AsyncSession,
    *,
    lift_past_limits: bool = False,
    applied_rule_id: uuid.UUID | None = None,
    only_rule_id: uuid.UUID | None = None,
) -> None:
    """Run the diary's enabled auto-creation rules against *event_id*.

    An event gets at most one entry. Every matching rule is recorded against
    that entry; when they disagree about grouping, the oldest rule decides.
    A copy of a happening already in the diary joins its entry instead (workers/twins.py).
    An event that has not ended yet is left alone, to be evaluated later.

    Each rule takes only what may_take allows, unless *lift_past_limits*, or it is
    *applied_rule_id*, which the owner asked to apply to past days. With *only_rule_id*, only
    that rule runs.

    Queues the draft (``enqueue_entry_draft``) after commit, once per entry that needs it.
    """
    # Import here to avoid circular imports (tasks → rules → tasks)
    from app.workers.tasks import (  # noqa: PLC0415
        enqueue_entry_draft,
        queue_location_refresh,
        queue_redraft,
    )

    event_uuid = uuid.UUID(event_id)
    diary_uuid = uuid.UUID(diary_id)

    # A read-only diary makes no entries. The event stays unevaluated, so it is
    # picked up if the owner upgrades.
    diary = await db.get(Diary, diary_uuid)
    if diary is not None and await is_diary_read_only(db, diary):
        log.info("diary_read_only_skip", diary_id=diary_id, where="rules")
        return

    # The name rule first, then the event: pick_past_matches locks in that order too. A
    # shared lock, so the picks can't change between here and the commit.
    if not lift_past_limits:
        await db.execute(
            select(AutoCreationRule.id)
            .where(
                AutoCreationRule.diary_id == diary_uuid,
                AutoCreationRule.source == "auto_name",
            )
            .with_for_update(read=True)
        )

    # Then the happening (row 101): two copies of it evaluated at once must not each make
    # an entry. Twins start together, so the start names it.
    from app.workers import twins  # noqa: PLC0415 (twins imports this module)

    occurred_at = (
        await db.execute(select(Event.occurred_at).where(Event.id == event_uuid))
    ).scalar_one_or_none()
    await twins.lock_happening(db, diary_uuid, occurred_at)

    # Row lock: two evaluations of one event must not both create an entry.
    result = await db.execute(select(Event).where(Event.id == event_uuid).with_for_update())
    event = result.scalar_one_or_none()
    if event is None:
        log.warning("evaluate_rules_event_not_found", event_id=event_id)
        return

    if event.entry_id is not None:
        return

    calendar = (
        await db.execute(
            select(DiaryCalendarFilter).where(
                DiaryCalendarFilter.diary_id == event.diary_id,
                DiaryCalendarFilter.google_calendar_id == event.calendar_id,
            )
        )
    ).scalar_one_or_none()
    if calendar is not None and not calendar.enabled:
        # Turned off (row 76). Left unevaluated, for when it is turned on again.
        return

    now = datetime.now(tz=UTC)
    if event.ends_at is not None and event.ends_at > now:
        # Not over yet. The scan after it ends picks it up.
        return

    if is_unread(event):
        # It may be private. Left unevaluated: the next read of its calendar tells.
        return

    # From here on the event counts as evaluated, whatever the outcome.
    evaluated_before = event.rules_evaluated_at
    event.rules_evaluated_at = now

    rules_query = (
        select(AutoCreationRule)
        .where(AutoCreationRule.diary_id == diary_uuid)
        .where(AutoCreationRule.enabled.is_(True))
        # Oldest first: the first matching rule decides how the event is grouped.
        .order_by(AutoCreationRule.created_at.asc(), AutoCreationRule.id.asc())
    )
    if only_rule_id is not None:
        rules_query = rules_query.where(AutoCreationRule.id == only_rule_id)
    rules_result = await db.execute(rules_query)
    payload = event.payload or {}
    matching = [
        rule
        for rule in rules_result.scalars()
        if match_event(rule.condition, payload)
        and (lift_past_limits or rule.id == applied_rule_id or may_take(rule, event, now, calendar))
    ]

    entry_id: uuid.UUID | None = None
    needs_draft = False
    joined_without_draft = False
    joined_existing = False
    # Another copy of this happening is already in the diary (row 101): this one joins it,
    # whatever the rules say, and makes no draft. One in the trash, or erased from it, was
    # thrown out: none.
    twin_entry_id, twin_trashed = await twins.twin_entry(db, event)
    private = is_private(payload)  # it stays off entries until a person picks it
    if twin_entry_id is not None and not private:
        entry_id = twin_entry_id
        joined_without_draft = True  # this copy may be the one with the address
    # Asked after the trash, not before: an entry erased between the two is seen here.
    elif (
        twin_trashed
        or private
        or await twins.has_private_copy(db, event)
        or await erasing.was_erased(db, event)
    ):
        matching = []
    elif matching and await twins.has_unread_copy(db, event):
        # Its copy in another calendar may be private: wait for that one to be read.
        matching = []
        event.rules_evaluated_at = evaluated_before
    elif matching:
        entry_id, needs_draft, joined_without_draft, joined_existing = await _entry_for_event(
            db, event, diary_uuid, matching[0]
        )

    if entry_id is not None:
        event.entry_id = entry_id
        # Its copies evaluated earlier, that no rule took, go with it (row 101).
        await twins.join_copies(db, event, entry_id)
        for rule in matching:
            # Several events can share an entry, so the pair may already be recorded.
            already = await db.execute(
                select(EntryRuleMatch).where(
                    EntryRuleMatch.entry_id == entry_id,
                    EntryRuleMatch.rule_id == rule.id,
                )
            )
            if already.scalar_one_or_none() is None:
                db.add(EntryRuleMatch(entry_id=entry_id, rule_id=rule.id))

    # Commit first: a worker that picks the draft task up before this
    # transaction commits cannot see the entry and gives up.
    await db.commit()

    if entry_id is not None and needs_draft:
        try:
            if joined_existing:
                await queue_redraft(entry_id)  # coalesced; a new entry is drafted at once
            else:
                await enqueue_entry_draft(entry_id)
        except Exception:
            log.exception("evaluate_rules_llm_queue_failed", entry_id=str(entry_id))
    elif entry_id is not None and joined_without_draft:
        # This event may be in a different place from the ones already there.
        queue_location_refresh(entry_id)  # logs a queue outage itself


async def _entry_for_event(
    db: AsyncSession, event: Event, diary_id: uuid.UUID, rule: AutoCreationRule
) -> tuple[uuid.UUID | None, bool, bool, bool]:
    """Find or create the entry *event* belongs to, grouped as *rule* says.

    Returns ``(entry_id, needs_draft, joined_without_draft, joined_existing)``.
    ``entry_id`` is None only when the diary no longer exists or the parent threw the
    whole series out; otherwise a new entry is always created when none matches (plans
    cap AI drafts, not entries).
    ``joined_without_draft`` is True when the event joined an existing series
    entry that is not being redrafted, so its place needs a refresh.
    ``joined_existing`` is True when the event joined an existing spanning
    entry that is being redrafted, so the redraft is coalesced.
    """
    diary = (await db.execute(select(Diary).where(Diary.id == diary_id))).scalar_one_or_none()
    if diary is None:
        return None, False, False, False

    payload = event.payload or {}
    raw_event = {"start": payload.get("start", {}), "end": payload.get("end", {})}
    entry_date, entry_end_date = google_event_to_entry_date(raw_event, diary.timezone)
    if entry_date is None:
        entry_date = event.occurred_at.date() if event.occurred_at else _date.today()

    options = rule.options or {}
    recurring_event_id: str | None = payload.get("recurringEventId")
    per_series = options.get("recurring", "per_instance") == "per_series"
    spanning = options.get("multi_day") == "spanning"

    async def _new_entry(end_date: _date | None) -> uuid.UUID:
        entry = Entry(
            diary_id=diary_id,
            entry_date=entry_date,
            entry_end_date=end_date,
            status="draft",
            created_by="auto",
            creation_source="rule",
        )
        db.add(entry)
        await db.flush()
        return entry.id

    # An event without a series id is a single event: the rule gives it an entry of its own,
    # below. Whether that one was erased, the caller has asked already (erasing.was_erased).
    if per_series and recurring_event_id is not None:
        # One entry for the whole recurring series, tracked by a claim.
        claim = (
            await db.execute(
                select(RuleSeriesClaim)
                .where(RuleSeriesClaim.rule_id == rule.id)
                .where(RuleSeriesClaim.recurring_event_id == recurring_event_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if claim is not None:
            return claim.entry_id, False, True, False

        # The series entry was thrown out and since erased, its claim with it.
        if await erasing.series_was_erased(db, diary_id, rule.id, recurring_event_id):
            return None, False, False, False

        new_id = await _new_entry(None)  # series entries don't span
        db.add(
            RuleSeriesClaim(rule_id=rule.id, recurring_event_id=recurring_event_id, entry_id=new_id)
        )
        return new_id, True, False, False

    if spanning:
        # Join an existing rule-created entry with exactly the same date range
        # (NULL end matches NULL end). Manual entries are never grouped into.
        end_predicate: ColumnElement[bool] = (
            Entry.entry_end_date.is_(None)
            if entry_end_date is None
            else Entry.entry_end_date == entry_end_date
        )
        existing = (
            await db.execute(
                select(Entry)
                .where(
                    and_(
                        Entry.diary_id == diary_id,
                        Entry.entry_date == entry_date,
                        end_predicate,
                        Entry.creation_source == "rule",
                        Entry.deleted_at.is_(None),
                    )
                )
                .order_by(Entry.created_at.asc())
                .limit(1)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if existing is not None:
            log.info(
                "rules_event_grouped",
                entry_id=str(existing.id),
                event_id=str(event.id),
                diary_id=str(diary_id),
                rule_id=str(rule.id),
                entry_date=str(entry_date),
                entry_end_date=str(entry_end_date) if entry_end_date else None,
            )
            # Redraft so the text covers the event that just joined; the
            # caller coalesces a burst of joins into one redraft.
            return existing.id, True, False, True

    new_id = await _new_entry(entry_end_date if spanning else None)
    return new_id, True, False, False
