"""Endpoints for managing auto-creation rules: CRUD, preview, and apply."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

import structlog
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.agreement import ai_allowed
from app.core.auth import get_current_user
from app.core.database import get_db
from app.core.text import InputModel
from app.models import AutoCreationRule, Diary, Entry, Event, User
from app.routers.v1.diaries import _get_diary_or_404
from app.routers.v1.entries import _get_entry_or_404
from app.services.always_rule import always_title, make_always_rule
from app.services.calendar_choice import turned_on
from app.services.private_events import is_read
from app.services.read_only import ensure_diary_writable
from app.services.rule_suggestions import (
    MIN_PUBLISHED,
    SuggestionLimitReached,
    SuggestionsFailed,
    count_published,
    has_try,
    load_input,
    suggest,
)
from app.services.self_share import ASK, Sharing, with_sharing
from app.services.tier import ensure_backfill_allowed
from app.workers.rules import tidy

log = structlog.get_logger()

router = APIRouter(tags=["rules"])

# ---------------------------------------------------------------------------
# Condition tree constants
# ---------------------------------------------------------------------------

_VALID_FIELDS = {"title", "description", "location", "attendee_email"}
_VALID_LEAF_OPS = {"contains", "contains_word", "equals", "not_contains"}
_VALID_GROUP_OPS = {"AND", "OR"}


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------


class RuleOptions(InputModel):
    recurring: str = "per_instance"  # "per_instance" | "per_series"
    multi_day: str = "per_day"  # "per_day" | "spanning"


class RuleCreate(InputModel):
    name: str
    condition: dict  # validated as condition tree
    options: RuleOptions = Field(default_factory=RuleOptions)
    enabled: bool = True
    sharing: Sharing = ASK
    # "ai": an AI suggestion the owner added. Only the server sets the auto kinds.
    source: Literal["user", "ai"] = "user"


class RulePatch(InputModel):
    name: str | None = None
    condition: dict | None = None
    options: RuleOptions | None = None
    enabled: bool | None = None
    sharing: Sharing | None = None


class RuleOut(BaseModel):
    id: uuid.UUID
    diary_id: uuid.UUID
    name: str
    condition: dict
    options: dict
    enabled: bool
    # What happens to the entries it makes (row 169). Never in `options`: a page opened before
    # that release sends those back without it.
    sharing: Sharing
    source: str  # "user" | "auto_name" | "auto_learned" | "ai"
    conditions_edited: bool  # the owner has changed the conditions
    last_applied_at: datetime | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}

    @field_validator("options")
    @classmethod
    def _without_sharing(cls, options: dict) -> dict:
        return {k: v for k, v in options.items() if k not in AutoCreationRule.SHARING_KEYS}


class PreviewBody(InputModel):
    condition: dict
    options: RuleOptions = Field(default_factory=RuleOptions)


class PreviewOut(BaseModel):
    matched_count: int
    total_evaluated: int
    threshold_exceeded: bool  # True if matched_count > 30
    sample: list[dict]  # up to 10 matched event summaries


class ApplyBody(BaseModel):
    days: int = Field(ge=1, le=365)


class AlwaysAskOut(BaseModel):
    title: str | None  # None: nothing to ask


class AlwaysRuleBody(InputModel):
    title: str  # the title the owner was shown


class SuggestionsReadyOut(BaseModel):
    ready: bool  # enough published entries made from calendar events


class SuggestionOut(BaseModel):
    name: str
    condition: dict
    matched_count: int  # in the last 90 days
    examples: list[dict]  # up to 3 of those events, newest first

    model_config = {"from_attributes": True}


class SuggestionsOut(BaseModel):
    suggestions: list[SuggestionOut]


# ---------------------------------------------------------------------------
# Condition tree validator
# ---------------------------------------------------------------------------


def _validate_condition(
    condition: dict, _depth: int = 0, _leaf_count: list[int] | None = None
) -> None:
    """Recursively validate a condition tree. Raises ValueError on any problem."""
    if _leaf_count is None:
        _leaf_count = [0]
    if _depth >= 5:
        raise ValueError("condition tree exceeds maximum depth of 5")
    op = condition.get("op")
    if op in _VALID_GROUP_OPS:
        children = condition.get("children") or []
        if len(children) > 20:
            raise ValueError("group has more than 20 children")
        for child in children:
            _validate_condition(child, _depth + 1, _leaf_count)
    else:
        # Leaf node
        _leaf_count[0] += 1
        if _leaf_count[0] > 50:
            raise ValueError("condition tree exceeds 50 leaves")
        if condition.get("field") not in _VALID_FIELDS:
            raise ValueError(f"unknown field: {condition.get('field')!r}")
        if condition.get("op") not in _VALID_LEAF_OPS:
            raise ValueError(f"unknown op: {condition.get('op')!r}")
        if not _leaf_value(condition):
            raise ValueError("leaf value must not be empty")


def _leaf_value(leaf: dict) -> str:
    return tidy(str(leaf.get("value") or ""))


def clean_condition(condition: dict) -> dict:
    """A valid condition as it is saved: values tidied, the unused ``case_sensitive`` dropped."""
    cleaned = {key: val for key, val in condition.items() if key != "case_sensitive"}
    if condition.get("op") in _VALID_GROUP_OPS:
        cleaned["children"] = [clean_condition(c) for c in condition.get("children") or []]
    else:
        cleaned["value"] = _leaf_value(condition)
    return cleaned


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _get_rule_or_404(
    rule_id: uuid.UUID,
    user: User,
    db: AsyncSession,
) -> tuple[AutoCreationRule, Diary]:
    """Load a rule the caller owns. Rules are the diary owner's alone (S-14):
    anyone else with access to the diary gets 403."""
    result = await db.execute(
        select(AutoCreationRule).where(AutoCreationRule.id == rule_id)
    )
    rule = result.scalar_one_or_none()
    if rule is None:
        raise HTTPException(status_code=404, detail="not_found")

    # Verify the requesting user has access to the diary this rule belongs to.
    diary, _ = await _get_diary_or_404(rule.diary_id, user, db, require_owner=True)
    return rule, diary


async def _get_own_entry_or_404(
    entry_id: uuid.UUID, user: User, db: AsyncSession
) -> tuple[Entry, Diary]:
    """An entry in a diary the caller owns. Anyone else who can see the entry gets 403."""
    entry, diary, _ = await _get_entry_or_404(entry_id, user, db)
    await _get_diary_or_404(diary.id, user, db, require_owner=True)
    return entry, diary


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get(
    "/diaries/{diary_id}/rules",
    response_model=list[RuleOut],
)
async def list_rules(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[RuleOut]:
    """List all auto-creation rules for a diary. Owner only (S-14)."""
    await _get_diary_or_404(diary_id, user, db, require_owner=True)

    result = await db.execute(
        select(AutoCreationRule)
        .where(AutoCreationRule.diary_id == diary_id)
        .order_by(AutoCreationRule.created_at)
    )
    return [RuleOut.model_validate(r) for r in result.scalars()]


@router.post(
    "/diaries/{diary_id}/rules",
    response_model=RuleOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_rule(
    diary_id: uuid.UUID,
    body: RuleCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> RuleOut:
    """Create a new auto-creation rule. Owner only (S-14)."""
    diary, _ = await _get_diary_or_404(diary_id, user, db, require_owner=True)
    await ensure_diary_writable(db, diary)

    try:
        _validate_condition(body.condition)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    condition = clean_condition(body.condition)
    if body.source == "ai":
        # A repeated tap gets the rule the first one made. Row lock on the diary: two taps at
        # once must not both make one. FOR NO KEY UPDATE, as in make_always_rule.
        await db.execute(
            select(Diary.id).where(Diary.id == diary_id).with_for_update(key_share=True)
        )
        made = await db.execute(
            select(AutoCreationRule)
            .where(
                AutoCreationRule.diary_id == diary_id,
                AutoCreationRule.source == "ai",
                AutoCreationRule.enabled.is_(body.enabled),
                AutoCreationRule.condition == condition,
            )
            .limit(1)
        )
        existing = made.scalar_one_or_none()
        if existing is not None:
            return RuleOut.model_validate(existing)

    rule = AutoCreationRule(
        diary_id=diary_id,
        name=body.name,
        condition=condition,
        options=with_sharing(body.options.model_dump(), body.sharing, datetime.now(tz=UTC)),
        enabled=body.enabled,
        source=body.source,
    )
    db.add(rule)
    await db.commit()
    await db.refresh(rule)
    return RuleOut.model_validate(rule)


@router.get(
    "/diaries/{diary_id}/rules/suggestions",
    response_model=SuggestionsReadyOut,
)
async def suggestions_ready(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> SuggestionsReadyOut:
    """Whether the AI has enough to learn from. Owner only. Sends nothing to it."""
    await _get_diary_or_404(diary_id, user, db, require_owner=True)
    return SuggestionsReadyOut(ready=await count_published(db, diary_id) >= MIN_PUBLISHED)


@router.post(
    "/diaries/{diary_id}/rules/suggestions",
    response_model=SuggestionsOut,
)
async def suggest_rules(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> SuggestionsOut:
    """Rules the AI suggests from events behind published entries. Owner only; saves nothing."""
    diary, _ = await _get_diary_or_404(diary_id, user, db, require_owner=True)
    await ensure_diary_writable(db, diary)
    # Row 112: owner only, so the caller's agreement is the owner's.
    if not ai_allowed(user):
        raise HTTPException(status_code=409, detail={"code": "ai_agreement_required"})

    now = datetime.now(tz=UTC)
    if await count_published(db, diary_id) < MIN_PUBLISHED:
        raise HTTPException(status_code=409, detail={"code": "not_enough_entries"})
    try:
        if not await has_try(user.id, now):  # before the events are loaded
            raise SuggestionLimitReached
        data = await load_input(db, diary_id, now, diary.timezone)
        # The AI can take a minute: hold no database connection meanwhile.
        await db.close()
        found = await suggest(user.id, data, now, diary_id)
    except SuggestionLimitReached:
        raise HTTPException(status_code=429, detail={"code": "suggestion_limit"}) from None
    except SuggestionsFailed:
        raise HTTPException(status_code=502, detail={"code": "suggestions_failed"}) from None
    return SuggestionsOut(suggestions=[SuggestionOut.model_validate(s) for s in found])


@router.get(
    "/rules/{rule_id}",
    response_model=RuleOut,
)
async def get_rule(
    rule_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> RuleOut:
    """Retrieve a single rule by ID."""
    rule, _ = await _get_rule_or_404(rule_id, user, db)
    return RuleOut.model_validate(rule)


@router.patch(
    "/rules/{rule_id}",
    response_model=RuleOut,
)
async def patch_rule(
    rule_id: uuid.UUID,
    body: RulePatch,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> RuleOut:
    """Partially update a rule."""
    rule, diary = await _get_rule_or_404(rule_id, user, db)
    await ensure_diary_writable(db, diary)

    if body.condition is not None:
        try:
            _validate_condition(body.condition)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Row lock: the name rule may be following a new name right now (services/name_rule.py),
    # or another tab deleting the rule. FOR NO KEY UPDATE: does not wait on rows being
    # inserted that point at the rule.
    try:
        await db.refresh(rule, ["condition", "options"], with_for_update={"key_share": True})
    except InvalidRequestError:  # deleted since it was loaded above
        raise HTTPException(status_code=404, detail="not_found") from None
    if body.name is not None:
        rule.name = body.name
    if body.condition is not None:
        # The edit page sends the conditions every time, so compare.
        condition = clean_condition(body.condition)
        if condition != clean_condition(rule.condition):
            rule.conditions_edited_at = datetime.now(tz=UTC)
        rule.condition = condition
    if body.options is not None:
        kept = {k: v for k, v in rule.options.items() if k in AutoCreationRule.SHARING_KEYS}
        rule.options = body.options.model_dump() | kept
    if body.sharing is not None:
        rule.options = with_sharing(rule.options, body.sharing, datetime.now(tz=UTC))
    if body.enabled is not None:
        rule.enabled = body.enabled

    # Read back before the commit lets go of the lock.
    await db.flush()
    await db.refresh(rule)
    await db.commit()
    return RuleOut.model_validate(rule)


@router.delete(
    "/rules/{rule_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_rule(
    rule_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    """Hard-delete a rule (cascade handles EntryRuleMatch / RuleSeriesClaim)."""
    rule, diary = await _get_rule_or_404(rule_id, user, db)
    await ensure_diary_writable(db, diary)

    await db.delete(rule)
    await db.commit()


@router.post(
    "/diaries/{diary_id}/rules/preview",
    response_model=PreviewOut,
)
async def preview_rule(
    diary_id: uuid.UUID,
    body: PreviewBody,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PreviewOut:
    """Preview how many events a condition would match over the last 90 days.

    Owner only: it searches the owner's whole synced calendar (S-14).
    """
    diary, _ = await _get_diary_or_404(diary_id, user, db, require_owner=True)
    await ensure_diary_writable(db, diary)

    try:
        _validate_condition(body.condition)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    cutoff = datetime.now(tz=UTC) - timedelta(days=90)
    result = await db.execute(
        select(Event)
        .where(Event.diary_id == diary_id)
        .where(Event.occurred_at >= cutoff)
        .where(turned_on(), is_read())
        .order_by(Event.occurred_at.desc())
        .limit(5000)
    )
    events = list(result.scalars())

    from app.workers.rules import match_event  # noqa: PLC0415

    matched: list[Event] = []
    for event in events:
        if match_event(body.condition, event.payload or {}):
            matched.append(event)

    sample = [
        {
            "summary": (event.payload or {}).get("summary", ""),
            "occurred_at": event.occurred_at.isoformat() if event.occurred_at else None,
            "location": (event.payload or {}).get("location", ""),
        }
        for event in matched[:10]
    ]

    return PreviewOut(
        matched_count=len(matched),
        total_evaluated=len(events),
        threshold_exceeded=len(matched) > 30,
        sample=sample,
    )


@router.post(
    "/rules/{rule_id}/apply",
    response_model=dict,
)
async def apply_rule(
    rule_id: uuid.UUID,
    body: ApplyBody,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict:
    """Queue a backfill job to apply a rule over the past N days."""
    rule, diary = await _get_rule_or_404(rule_id, user, db)
    await ensure_diary_writable(db, diary)
    if not rule.enabled:
        # The worker skips a rule that is off, so nothing would come of it (row 84).
        raise HTTPException(status_code=409, detail="rule_disabled")
    ensure_backfill_allowed(user.subscription_tier, body.days)

    try:
        from app.workers.tasks import apply_rule_backfill  # noqa: PLC0415

        apply_rule_backfill.delay(str(rule.id), body.days)
    except Exception:
        log.exception(
            "Failed to queue apply_rule_backfill for rule %s", rule.id
        )

    return {"queued": True}


@router.get(
    "/entries/{entry_id}/always-rule",
    response_model=AlwaysAskOut,
)
async def get_always_rule(
    entry_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> AlwaysAskOut:
    """The title to ask "Always add ...?" about, after a manual pick. Owner only."""
    entry, diary = await _get_own_entry_or_404(entry_id, user, db)
    return AlwaysAskOut(title=await always_title(db, entry, diary))


@router.post(
    "/entries/{entry_id}/always-rule",
    response_model=RuleOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_always_rule(
    entry_id: uuid.UUID,
    body: AlwaysRuleBody,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> RuleOut:
    """Yes to "Always add ...?": make the rule for that title. Owner only."""
    entry, diary = await _get_own_entry_or_404(entry_id, user, db)
    await ensure_diary_writable(db, diary)

    rule = await make_always_rule(db, entry, diary, body.title)
    if rule is None:
        raise HTTPException(status_code=409, detail="not_offered")
    await db.commit()
    await db.refresh(rule)
    return RuleOut.model_validate(rule)
