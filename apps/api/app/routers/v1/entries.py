from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Annotated, Literal

import pytz
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models import (
    Diary,
    DiaryDraftView,
    Entry,
    EntryPhoto,
    EntryRuleMatch,
    Event,
    LLMGeneration,
    User,
)
from app.routers.v1.diaries import _get_diary_or_404
from app.services.ai_draft_jobs import AiStatus, ai_statuses, diary_ai_statuses
from app.services.ai_drafts import ai_draft_usage
from app.services.draft_review import review_version
from app.services.flagged_words import still_present
from app.services.plan_view import OwnerPlanOut, owner_plan_out
from app.services.read_only import ensure_diary_writable
from app.services.talk import TalkCounts, talk_counts
from app.services.tier import tier_limit_error
from app.workers.twins import collapse as collapse_twins
from app.workers.tz_utils import entry_dates_from_events

router = APIRouter(tags=["entries"])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class EntryCreate(BaseModel):
    entry_date: date
    entry_end_date: date | None = None
    title: str | None = None
    body_markdown: str | None = None

    @model_validator(mode="after")
    def _end_not_before_start(self) -> EntryCreate:
        if self.entry_end_date is not None and self.entry_end_date < self.entry_date:
            raise ValueError("entry_end_date must be on or after entry_date")
        return self


class LocationIn(BaseModel):
    """A place the parent chose, from the city search."""

    name: Annotated[str, Field(min_length=1, max_length=200)]
    lat: Annotated[float, Field(ge=-90, le=90)]
    lon: Annotated[float, Field(ge=-180, le=180)]


class LocationOut(BaseModel):
    name: str | None  # None for a photo's GPS until the town list is loaded (row 89)
    # Exact coordinates go to the diary owner only: a photo's GPS can pinpoint a
    # home or a school. Everyone else gets None (item 24).
    lat: float | None
    lon: float | None
    source: str  # parent | photo | event | home
    # A photo place whose nearest town is more than 25 km away (row 89).
    far: bool = False


class EntryPatch(BaseModel):
    title: str | None = None
    body_markdown: str | None = None
    entry_date: date | None = None
    entry_end_date: date | None = None
    # null = go back to the automatic place
    location: LocationIn | None = None
    # null = the diary's time zone
    tz_override: str | None = None

    @field_validator("tz_override")
    @classmethod
    def _known_time_zone(cls, value: str | None) -> str | None:
        # pytz is what reads it when the entry's dates are worked out.
        if value is not None and value not in pytz.all_timezones_set:
            raise ValueError("unknown_time_zone")
        return value

    @model_validator(mode="after")
    def _entry_date_not_null(self) -> EntryPatch:
        # entry_date is NOT NULL; an explicit null would otherwise surface as a 500.
        if "entry_date" in self.model_fields_set and self.entry_date is None:
            raise ValueError("entry_date cannot be null")
        return self


class PublishIn(BaseModel):
    # The `review_version` of the draft the person read. Left out: published as it is.
    version: Annotated[str, Field(max_length=64)] | None = None


class EventOut(BaseModel):
    id: uuid.UUID
    source: str
    occurred_at: datetime | None
    summary: str
    description: str
    location: str
    start: dict
    end: dict
    attendees: list[dict]
    status: str

    model_config = {"from_attributes": False}  # built manually from payload


class RuleMatchOut(BaseModel):
    rule_id: uuid.UUID
    rule_name: str
    matched_at: datetime

    model_config = {"from_attributes": False}


class LLMGenerationSummaryOut(BaseModel):
    id: uuid.UUID
    status: str  # "success" | "failed"
    error: str | None
    created_at: datetime
    mode: str  # "events" | "polish" | "hybrid" | "none"
    model: str | None

    model_config = ConfigDict(from_attributes=True)


class EnrichmentOut(BaseModel):
    id: uuid.UUID
    kind: str
    source: str | None
    payload: dict
    captured_for_at: datetime | None
    fetched_at: datetime
    model_config = {"from_attributes": True}


class SuggestionOut(BaseModel):
    """The AI's pending version of an entry that already has text."""

    title: str | None
    body_markdown: str
    flagged_tokens: list[str]
    body_source: str
    created_at: datetime


class EntryOut(BaseModel):
    id: uuid.UUID
    diary_id: uuid.UUID
    entry_date: date
    entry_end_date: date | None
    title: str | None
    body_markdown: str | None
    flagged_tokens: list[str] | None
    status: str
    created_by: str
    published_at: datetime | None
    deleted_at: datetime | None
    created_at: datetime
    updated_at: datetime
    body_source: str = "llm"
    creation_source: str = "manual"
    events: list[EventOut] = []
    rule_matches: list[RuleMatchOut] = []
    last_generation: LLMGenerationSummaryOut | None = None
    photos: list = []
    enrichments: list[EnrichmentOut] = []
    suggestion: SuggestionOut | None = None
    location: LocationOut | None = None
    tz_override: str | None = None
    can_edit: bool = False  # the caller may edit this entry (not a viewer)
    plan: OwnerPlanOut | None = None  # the diary owner's plan; set on GET /entries/{id} only
    # The diary owner's temperature unit, for weather on the entry; GET /entries/{id} only.
    temperature_unit: Literal["F", "C"] | None = None
    # An AI draft is queued or being written for this entry. Set by the list, the single
    # GET and regenerate; None everywhere else.
    ai_status: AiStatus | None = None
    # Row 122: how many reactions and comments. Set by the list, for published entries.
    talk: TalkCounts | None = None
    # Drafts, for those who may publish them: what this copy says (see publish_entry).
    review_version: str | None = None

    model_config = {"from_attributes": True}


# ---------------------------------------------------------------------------
# ORM → schema helpers
# ---------------------------------------------------------------------------


def _event_out_from_orm(event: Event, *, exact_places: bool = False) -> EventOut:
    """*exact_places*: the caller is the diary owner. Anyone else gets no
    location text (often a street address) and no attendees (S-13)."""
    p = event.payload or {}
    return EventOut(
        id=event.id,
        source=event.source,
        occurred_at=event.occurred_at,
        summary=p.get("summary", ""),
        description=p.get("description", ""),
        location=p.get("location", "") if exact_places else "",
        start=p.get("start", {}),
        end=p.get("end", {}),
        attendees=p.get("attendees", []) if exact_places else [],
        status=p.get("status", ""),
    )


def _entry_out_from_orm(
    entry: Entry, *, can_edit: bool = False, exact_places: bool = False
) -> EntryOut:
    """The API view of *entry*. A pending AI suggestion is shown only to editors.

    *exact_places*: the caller is the diary owner. Only then do the entry's
    place and its photos carry coordinates, and its events their location
    text and attendees; for anyone else they are empty, because a photo's GPS
    or an event's address can pinpoint a home or a school (S-12, S-13).
    """
    from app.routers.v1.photos import _photo_out

    # Each happening once (row 101): its copies in the calendar are one event here.
    events_out = [
        _event_out_from_orm(e, exact_places=exact_places)
        for e in collapse_twins(
            sorted(entry.events, key=lambda e: e.occurred_at or datetime.min.replace(tzinfo=UTC))
        )
    ]
    # Viewers get no capture rule and no AI details: an entry reads as the owner's own.
    rule_matches_out = [
        RuleMatchOut(
            rule_id=match.rule_id,
            rule_name=match.rule.name if match.rule else "",
            matched_at=match.matched_at,
        )
        for match in entry.rule_matches
        if can_edit
    ]
    gens = entry.llm_generations if can_edit else []
    last_gen: LLMGenerationSummaryOut | None = None
    if gens:
        latest = sorted(gens, key=lambda g: g.created_at, reverse=True)[0]
        last_gen = LLMGenerationSummaryOut(
            id=latest.id,
            status=latest.status,
            error=latest.error,
            created_at=latest.created_at,
            mode=latest.mode,
            model=latest.model,
        )
    photos_out = [
        _photo_out(ep.photo)
        if exact_places
        else _photo_out(ep.photo).model_copy(update={"lat": None, "lon": None})
        for ep in sorted(
            entry.entry_photos,
            key=lambda ep: (ep.position is None, ep.position or 0),
        )
        if ep.photo is not None and ep.photo.deleted_at is None
    ]
    enrichments_out = [EnrichmentOut.model_validate(e) for e in entry.enrichments]
    suggestion_out: SuggestionOut | None = None
    if can_edit and entry.suggested_body_markdown is not None:
        suggestion_out = SuggestionOut(
            title=entry.suggested_title,
            body_markdown=entry.suggested_body_markdown,
            flagged_tokens=entry.suggested_flagged_tokens or [],
            body_source=entry.suggested_body_source or "llm",
            created_at=entry.suggested_at or entry.updated_at,
        )
    return EntryOut(
        id=entry.id,
        diary_id=entry.diary_id,
        entry_date=entry.entry_date,
        entry_end_date=entry.entry_end_date,
        title=entry.title,
        body_markdown=entry.body_markdown,
        flagged_tokens=entry.flagged_tokens,
        status=entry.status,
        created_by=entry.created_by,
        published_at=entry.published_at,
        deleted_at=entry.deleted_at,
        created_at=entry.created_at,
        updated_at=entry.updated_at,
        body_source=entry.body_source,
        creation_source=entry.creation_source,
        events=events_out,
        rule_matches=rule_matches_out,
        last_generation=last_gen,
        photos=photos_out,
        enrichments=enrichments_out,
        suggestion=suggestion_out,
        location=(
            LocationOut(
                name=entry.location_name,
                lat=float(entry.lat) if exact_places else None,
                lon=float(entry.lon) if exact_places else None,
                source=entry.location_source or "parent",
                far=entry.location_far,
            )
            if entry.lat is not None and entry.lon is not None
            else None
        ),
        tz_override=entry.tz_override,
        can_edit=can_edit,
        review_version=review_version(entry) if can_edit and entry.status == "draft" else None,
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _entry_text(entry: Entry) -> str:
    return f"{entry.title or ''}\n{entry.body_markdown or ''}"


def _clear_suggestion(entry: Entry) -> None:
    entry.suggested_title = None
    entry.suggested_body_markdown = None
    entry.suggested_flagged_tokens = None
    entry.suggested_body_source = None
    entry.suggested_at = None


# Everything `_entry_out_from_orm` reads.
ENTRY_LOADS = (
    selectinload(Entry.events),
    selectinload(Entry.rule_matches).selectinload(EntryRuleMatch.rule),
    selectinload(Entry.llm_generations),
    selectinload(Entry.entry_photos).selectinload(EntryPhoto.photo),
    selectinload(Entry.enrichments),
)


async def _get_entry_or_404(
    entry_id: uuid.UUID,
    user: User,
    db: AsyncSession,
    require_editor: bool = False,
) -> tuple[Entry, Diary, str | None]:
    result = await db.execute(
        select(Entry)
        .options(*ENTRY_LOADS)
        .where(Entry.id == entry_id, Entry.deleted_at.is_(None))
    )
    entry = result.scalar_one_or_none()
    if entry is None:
        raise HTTPException(status_code=404, detail="not_found")

    diary, role = await _get_diary_or_404(entry.diary_id, user, db)

    if require_editor and role == "viewer":
        raise HTTPException(status_code=403, detail="forbidden")

    # Viewers cannot see drafts
    if entry.status == "draft" and role == "viewer":
        raise HTTPException(status_code=404, detail="not_found")

    return entry, diary, role


async def lock_live_entry(db: AsyncSession, entry_id: uuid.UUID) -> None:
    """Hold the entry until commit; 404 if it went to the trash since it was read.

    The scan puts duplicate and cancelled drafts in the trash (workers/twins.py,
    workers/event_changes.py). Without this a save that waited for that would succeed, and
    what the parent wrote would be in the trash.
    """
    live = await db.execute(
        select(Entry.id)
        .where(Entry.id == entry_id, Entry.deleted_at.is_(None))
        .with_for_update(key_share=True)
    )
    if live.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="not_found")


# Timeline order, newest first. `id` is the final tie-breaker so the order is
# total and a cursor always resumes at exactly one place.
ENTRY_TIMELINE_ORDER = (Entry.entry_date.desc(), Entry.created_at.desc(), Entry.id.desc())


def _after_cursor(entry_date: date, created_at: datetime, entry_id: uuid.UUID):
    """Predicate for entries that sort strictly after the given one in timeline order."""
    return or_(
        Entry.entry_date < entry_date,
        and_(Entry.entry_date == entry_date, Entry.created_at < created_at),
        and_(
            Entry.entry_date == entry_date,
            Entry.created_at == created_at,
            Entry.id < entry_id,
        ),
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/diaries/{diary_id}/entries/trash", response_model=list[EntryOut])
async def list_deleted_entries(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[EntryOut]:
    # Raw ownership check — intentionally allows deleted diaries so their entries can be restored
    result = await db.execute(
        select(Diary).where(Diary.id == diary_id, Diary.owner_user_id == user.id)
    )
    if result.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="not_found")
    entry_result = await db.execute(
        select(Entry)
        .options(
            selectinload(Entry.events),
            selectinload(Entry.rule_matches).selectinload(EntryRuleMatch.rule),
            selectinload(Entry.llm_generations),
            selectinload(Entry.entry_photos).selectinload(EntryPhoto.photo),
            selectinload(Entry.enrichments),
        )
        .where(Entry.diary_id == diary_id, Entry.deleted_at.is_not(None))
        .order_by(Entry.deleted_at.desc())
    )
    # Owner-only (the query above checks owner_user_id).
    return [
        _entry_out_from_orm(e, can_edit=True, exact_places=True) for e in entry_result.scalars()
    ]


class AiStatusMapOut(BaseModel):
    entries: dict[str, AiStatus]
    # Row 100: drafts that are new for the caller (see new_draft_count). The diary page
    # opens on Published and polls this endpoint anyway, so the count rides along.
    new_drafts: int = 0


@router.get("/diaries/{diary_id}/entries/ai-status", response_model=AiStatusMapOut)
async def diary_ai_status(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> AiStatusMapOut:
    """Entries of this diary with an AI draft queued or being written.

    Viewers get none: they see only published entries, and a published entry's
    AI result is always a suggestion they cannot see, so the indicator would end
    with no visible change.
    """
    _, role = await _get_diary_or_404(diary_id, user, db)
    if role == "viewer":
        return AiStatusMapOut(entries={})
    statuses = await diary_ai_statuses(db, diary_id, published_only=False)
    new_drafts = await new_draft_count(db, diary_id, user.id, being_written=set(statuses))
    return AiStatusMapOut(entries={str(k): v for k, v in statuses.items()}, new_drafts=new_drafts)


async def new_draft_count(
    db: AsyncSession, diary_id: uuid.UUID, user_id: uuid.UUID, *, being_written: set[uuid.UUID]
) -> int:
    """Row 100: live drafts that are new for this person.

    New = not made by them by hand, and since they last opened the diary's Draft list either
    the AI finished writing it (unless they asked for that rewrite) or someone else made it. Drafts still being written are left
    out (the page says "Writing…" for those). Never opened the list: everything counts.
    """
    seen = func.coalesce(
        select(DiaryDraftView.seen_at)
        .where(DiaryDraftView.user_id == user_id, DiaryDraftView.diary_id == diary_id)
        .scalar_subquery(),
        datetime(1970, 1, 1, tzinfo=UTC),
    )
    ai_since = and_(
        exists().where(
            LLMGeneration.entry_id == Entry.id,
            LLMGeneration.status == "success",
            LLMGeneration.created_at > seen,
        ),
        # A rewrite they asked for themselves (Regenerate) isn't news to them.
        or_(Entry.ai_requested_by_user_id.is_(None), Entry.ai_requested_by_user_id != user_id),
    )
    typed_since = and_(Entry.created_by_user_id.is_not(None), Entry.created_at > seen)
    stmt = (
        select(func.count())
        .select_from(Entry)
        .where(
            Entry.diary_id == diary_id,
            Entry.status == "draft",
            Entry.deleted_at.is_(None),
            or_(Entry.created_by_user_id.is_(None), Entry.created_by_user_id != user_id),
            or_(ai_since, typed_since),
        )
    )
    if being_written:
        stmt = stmt.where(Entry.id.not_in(being_written))
    return (await db.scalar(stmt)) or 0


@router.post("/diaries/{diary_id}/drafts/seen", status_code=204)
async def mark_drafts_seen(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    """Row 100: the caller opened this diary's Draft list; its drafts are no longer new for
    them. The page calls this before loading the list, so a draft finishing in between is
    shown, not lost. Viewers never see drafts: nothing is stored for them."""
    _, role = await _get_diary_or_404(diary_id, user, db)
    if role == "viewer":
        return
    now = datetime.now(UTC)
    await db.execute(
        pg_insert(DiaryDraftView)
        .values(user_id=user.id, diary_id=diary_id, seen_at=now)
        .on_conflict_do_update(
            index_elements=[DiaryDraftView.user_id, DiaryDraftView.diary_id],
            set_={"seen_at": now},
        )
    )
    await db.commit()


@router.get("/diaries/{diary_id}/entries", response_model=list[EntryOut])
async def list_entries(
    diary_id: uuid.UUID,
    status_filter: str | None = Query(None, alias="status"),
    from_date: date | None = Query(None, alias="from"),
    to_date: date | None = Query(None, alias="to"),
    cursor: uuid.UUID | None = None,
    limit: int = Query(20, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[EntryOut]:
    diary, role = await _get_diary_or_404(diary_id, user, db)

    q = (
        select(Entry)
        .options(
            selectinload(Entry.events),
            selectinload(Entry.rule_matches).selectinload(EntryRuleMatch.rule),
            selectinload(Entry.llm_generations),
            selectinload(Entry.entry_photos).selectinload(EntryPhoto.photo),
            selectinload(Entry.enrichments),
        )
        .where(Entry.diary_id == diary_id, Entry.deleted_at.is_(None))
    )

    # Viewers only see published
    if role == "viewer":
        q = q.where(Entry.status == "published")
    elif status_filter:
        q = q.where(Entry.status == status_filter)

    if from_date:
        q = q.where(Entry.entry_date >= from_date)
    if to_date:
        q = q.where(Entry.entry_date <= to_date)

    if cursor is not None:
        # Keyset pagination: `cursor` is the id of the last entry on the previous
        # page; return the entries that sort after it.
        cursor_row = (
            await db.execute(
                select(Entry.entry_date, Entry.created_at, Entry.id).where(
                    Entry.id == cursor, Entry.diary_id == diary_id
                )
            )
        ).one_or_none()
        if cursor_row is None:
            raise HTTPException(status_code=400, detail="invalid_cursor")
        q = q.where(_after_cursor(cursor_row.entry_date, cursor_row.created_at, cursor_row.id))

    q = q.order_by(*ENTRY_TIMELINE_ORDER).limit(limit)

    result = await db.execute(q)
    outs = [
        _entry_out_from_orm(e, can_edit=role != "viewer", exact_places=role is None)
        for e in result.scalars()
    ]
    counts = await talk_counts(db, [o.id for o in outs if o.status == "published"])
    outs = [o.model_copy(update={"talk": counts.get(o.id)}) for o in outs]
    if role == "viewer":
        return outs  # no AI indicator for viewers, as in diary_ai_status
    statuses = await ai_statuses(db, [o.id for o in outs])
    return [o.model_copy(update={"ai_status": statuses.get(o.id)}) for o in outs]


@router.post(
    "/diaries/{diary_id}/entries", response_model=EntryOut, status_code=status.HTTP_201_CREATED
)
async def create_entry(
    diary_id: uuid.UUID,
    body: EntryCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> EntryOut:
    diary, role = await _get_diary_or_404(diary_id, user, db)
    if role == "viewer":
        raise HTTPException(status_code=403, detail="forbidden")
    await ensure_diary_writable(db, diary)

    entry = Entry(
        diary_id=diary_id,
        entry_date=body.entry_date,
        entry_end_date=body.entry_end_date,
        title=body.title,
        body_markdown=body.body_markdown,
        # Text supplied at creation is the person's own; an empty entry has
        # nothing a person wrote yet.
        body_source="user" if (body.body_markdown or "").strip() else "llm",
        status="draft",
        created_by="manual",
        created_by_user_id=user.id,  # row 100: new for everyone else
    )
    db.add(entry)
    await db.flush()
    await db.refresh(
        entry, ["events", "rule_matches", "llm_generations", "entry_photos", "enrichments"]
    )
    out = _entry_out_from_orm(entry, can_edit=True, exact_places=role is None)
    # Work out its place (home place, for now) so it gets weather (item 24).
    await db.commit()  # so the worker sees the entry
    from app.workers.tasks import queue_location_refresh

    queue_location_refresh(entry.id)
    return out


@router.get("/entries/{entry_id}", response_model=EntryOut)
async def get_entry(
    entry_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> EntryOut:
    entry, diary, role = await _get_entry_or_404(entry_id, user, db)
    out = _entry_out_from_orm(entry, can_edit=role != "viewer", exact_places=role is None)
    # The owner's numbers go to the owner and editors only, never to viewers.
    out.plan = None if role == "viewer" else await owner_plan_out(db, diary)
    owner = await db.get(User, diary.owner_user_id)
    out.temperature_unit = "C" if owner and owner.temperature_unit == "C" else "F"
    if role != "viewer":  # no AI indicator for viewers, as in diary_ai_status
        out.ai_status = (await ai_statuses(db, [entry.id])).get(entry.id)
    return out


@router.patch("/entries/{entry_id}", response_model=EntryOut)
async def patch_entry(
    entry_id: uuid.UUID,
    body: EntryPatch,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> EntryOut:
    entry, diary, role = await _get_entry_or_404(entry_id, user, db, require_editor=True)
    await ensure_diary_writable(db, diary)
    await lock_live_entry(db, entry_id)

    updates = body.model_dump(exclude_unset=True)
    location_set = "location" in updates
    tz_set = "tz_override" in updates
    updates.pop("location", None)
    new_tz = updates.pop("tz_override", None)
    dates_before = (entry.entry_date, entry.entry_end_date)
    # Record that a person has changed the words. Automatic clean-up (a
    # cancelled or moved event) only ever removes text nobody has touched.
    text_changed = any(
        field in updates and updates[field] != getattr(entry, field)
        for field in ("title", "body_markdown")
    )
    if text_changed:
        entry.body_source = "user"
    for field, value in updates.items():
        setattr(entry, field, value)
    if text_changed:
        # A warning goes once its word has left the text. A pending suggestion stays.
        entry.flagged_tokens = still_present(entry.flagged_tokens or [], _entry_text(entry))

    # Item 24: the parent's place, and a per-entry time zone that moves the
    # entry's dates to where its events happened.
    refetch_weather = False
    if location_set:
        if body.location is None:  # back to the automatic place, worked out by the worker
            entry.location_name = entry.lat = entry.lon = entry.location_source = None
            entry.location_far = False
        else:
            entry.location_name = body.location.name
            entry.lat, entry.lon = body.location.lat, body.location.lon
            entry.location_source = "parent"
            entry.location_far = False
        refetch_weather = True
    if tz_set and new_tz != entry.tz_override:
        entry.tz_override = new_tz
        # A date typed in the same save wins over the one worked out from events.
        typed_dates = "entry_date" in updates or "entry_end_date" in updates
        dates = (
            None
            if typed_dates
            else entry_dates_from_events(
                [e.payload or {} for e in entry.events], new_tz or diary.timezone
            )
        )
        if dates is not None:
            entry.entry_date, entry.entry_end_date = dates

    if entry.entry_end_date is not None and entry.entry_end_date < entry.entry_date:
        raise HTTPException(status_code=422, detail="entry_end_date_before_entry_date")
    if (entry.entry_date, entry.entry_end_date) != dates_before:
        refetch_weather = True  # weather is per day

    out = _entry_out_from_orm(entry, can_edit=True, exact_places=role is None)
    if refetch_weather:
        await db.commit()  # so the worker sees the change
        from app.workers.tasks import queue_location_refresh

        queue_location_refresh(entry.id, refetch_weather=True)
    return out


@router.post("/entries/{entry_id}/publish", response_model=EntryOut)
async def publish_entry(
    entry_id: uuid.UUID,
    body: PublishIn | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> EntryOut:
    """With the version the person read, a draft that has changed since stays a draft (409)."""
    entry, diary, role = await _get_entry_or_404(entry_id, user, db, require_editor=True)
    await ensure_diary_writable(db, diary)
    await lock_live_entry(db, entry_id)
    # As it is under the lock: it may have changed between the read above and the lock.
    await db.execute(
        select(Entry)
        .options(*ENTRY_LOADS)
        .where(Entry.id == entry_id)
        .execution_options(populate_existing=True)
    )
    if entry.status == "published":
        return _entry_out_from_orm(entry, can_edit=True, exact_places=role is None)
    if body is not None and body.version is not None and body.version != review_version(entry):
        raise HTTPException(status_code=409, detail="draft_changed")

    # entry_edit_diffs (design/04-llm-integration.md) is not captured yet: the
    # original LLM body is not stored separately, so there is nothing to diff.
    entry.status = "published"
    entry.published_at = datetime.now(tz=UTC)
    entry.published_by_user_id = user.id
    # Publishing is the parent's sign-off: warnings and any pending suggestion go.
    entry.flagged_tokens = []
    _clear_suggestion(entry)
    return _entry_out_from_orm(entry, can_edit=True, exact_places=role is None)


@router.post("/entries/{entry_id}/suggestion/accept", response_model=EntryOut)
async def accept_suggestion(
    entry_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> EntryOut:
    """Replace the entry's title and text with the AI's pending suggestion."""
    entry, diary, role = await _get_entry_or_404(entry_id, user, db, require_editor=True)
    await ensure_diary_writable(db, diary)
    if entry.suggested_body_markdown is None:
        raise HTTPException(status_code=409, detail="no_suggestion")

    old_warnings = entry.flagged_tokens or []
    published = entry.status == "published"
    if entry.suggested_title is not None:
        entry.title = entry.suggested_title
    entry.body_markdown = entry.suggested_body_markdown
    entry.body_source = entry.suggested_body_source or "llm"
    # The suggestion's own warnings, plus earlier ones whose word is still there:
    # a blend treats the old text as the parent's, so it would not re-flag them.
    warnings = list(entry.suggested_flagged_tokens or [])
    warnings += [w for w in still_present(old_warnings, _entry_text(entry)) if w not in warnings]
    # Accepting into a published entry is the parent's sign-off, as publishing is.
    entry.flagged_tokens = [] if published else warnings
    _clear_suggestion(entry)
    return _entry_out_from_orm(entry, can_edit=True, exact_places=role is None)


@router.delete("/entries/{entry_id}/suggestion", response_model=EntryOut)
async def dismiss_suggestion(
    entry_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> EntryOut:
    """Discard the AI's pending suggestion; the entry's text is unchanged."""
    entry, diary, role = await _get_entry_or_404(entry_id, user, db, require_editor=True)
    await ensure_diary_writable(db, diary)
    if entry.suggested_body_markdown is None:
        raise HTTPException(status_code=409, detail="no_suggestion")
    _clear_suggestion(entry)
    return _entry_out_from_orm(entry, can_edit=True, exact_places=role is None)


@router.post("/entries/{entry_id}/unpublish", response_model=EntryOut)
async def unpublish_entry(
    entry_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> EntryOut:
    entry, diary, role = await _get_entry_or_404(entry_id, user, db, require_editor=True)
    await ensure_diary_writable(db, diary)
    entry.status = "draft"
    entry.published_at = None
    return _entry_out_from_orm(entry, can_edit=True, exact_places=role is None)


@router.delete("/entries/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_entry(
    entry_id: uuid.UUID,
    only_draft: bool = False,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    """*only_draft*: 409 when someone has published it, so the family doesn't lose it."""
    entry, _, role = await _get_entry_or_404(entry_id, user, db, require_editor=True)
    if only_draft:
        await lock_live_entry(db, entry_id)
        await db.refresh(entry, ["status"])
        if entry.status != "draft":
            raise HTTPException(status_code=409, detail="not_a_draft")
    entry.deleted_at = datetime.now(tz=UTC)


@router.post("/entries/{entry_id}/restore", response_model=EntryOut)
async def restore_entry(
    entry_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> EntryOut:
    result = await db.execute(
        select(Entry)
        .options(
            selectinload(Entry.events),
            selectinload(Entry.rule_matches).selectinload(EntryRuleMatch.rule),
            selectinload(Entry.llm_generations),
            selectinload(Entry.entry_photos).selectinload(EntryPhoto.photo),
            selectinload(Entry.enrichments),
        )
        .where(Entry.id == entry_id)
    )
    entry = result.scalar_one_or_none()
    if entry is None:
        raise HTTPException(status_code=404, detail="not_found")
    diary, role = await _get_diary_or_404(entry.diary_id, user, db, require_owner=False)
    if role == "viewer":
        raise HTTPException(status_code=403, detail="forbidden")
    await ensure_diary_writable(db, diary)
    entry.deleted_at = None
    return _entry_out_from_orm(entry, can_edit=role != "viewer", exact_places=role is None)


@router.post("/entries/{entry_id}/regenerate", response_model=EntryOut)
async def regenerate_entry(
    entry_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> EntryOut:
    entry, diary, role = await _get_entry_or_404(entry_id, user, db, require_editor=True)
    await ensure_diary_writable(db, diary)
    # The owner's quota pays for the draft, whoever clicks. The worker is the authority
    # on spending; this is an early 403 so nothing is queued at 0 left.
    owner = await db.get(User, diary.owner_user_id)
    if owner is not None:
        usage = await ai_draft_usage(db, owner.id, owner.subscription_tier)
        if usage.left == 0:
            raise tier_limit_error(
                source="ai_draft",
                limit=usage.limit or 0,
                current=usage.used,
                needed=usage.used + 1,
                resets_on=usage.period.resets_on,
            )
    from app.workers.tasks import enqueue_entry_draft

    # Nothing about the entry changes here, so there is no commit to wait for.
    await enqueue_entry_draft(entry.id, trigger="regenerate", requested_by=user.id)
    out = _entry_out_from_orm(entry, can_edit=True, exact_places=role is None)
    out.ai_status = (await ai_statuses(db, [entry.id])).get(entry.id)
    return out
