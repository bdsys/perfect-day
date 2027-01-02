from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Annotated, Literal

import pytz
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.agreement import ai_allowed
from app.core.auth import get_current_user
from app.core.database import get_db
from app.core.text import InputModel
from app.middleware.rate_limit import REGENERATE_LIMIT, limiter
from app.models import (
    Diary,
    DiaryDraftView,
    Entry,
    EntryPhoto,
    EntryRuleMatch,
    Event,
    User,
)
from app.routers.v1.diaries import _get_diary_or_404
from app.services import erasing, self_share
from app.services.ai_draft_jobs import AiStatus, ai_statuses, diary_ai_statuses
from app.services.ai_drafts import ai_draft_usage
from app.services.child_age import entry_child_age
from app.services.draft_review import (
    ENTRY_LOADS,
    clear_suggestion,
    finish_draft,
    review_version,
)
from app.services.entry_access import (
    FINISHED,
    JUST_US,
    PUBLISHED,
    can_see,
    is_finished,
    may_edit,
    seen_by,
)
from app.services.flagged_words import still_present
from app.services.friends import MAX_FRIENDS
from app.services.new_drafts import new_drafts
from app.services.photo_order import photos_in_order
from app.services.plan_view import OwnerPlanOut, owner_plan_out
from app.services.profile import PersonOut, member_out
from app.services.read_only import ensure_diary_writable
from app.services.self_share import RunningOut, SelfShareOut
from app.services.tagged_entry import TaggedEntryOut, diary_of_tagged, guests, tagged_entry
from app.services.tags import add_tags, people_in, remove_tag, taggable
from app.services.talk import TalkCounts, talk_counts
from app.services.tier import tier_limit_error
from app.services.viewer_entry import ViewerEntryOut, viewer_entry
from app.services.who_can_see import WhoCanSeeOut, who_can_see
from app.workers.twins import collapse as collapse_twins
from app.workers.tz_utils import entry_dates_from_events

router = APIRouter(tags=["entries"])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class EntryCreate(InputModel):
    entry_date: date
    entry_end_date: date | None = None
    title: str | None = None
    body_markdown: str | None = None

    @model_validator(mode="after")
    def _end_not_before_start(self) -> EntryCreate:
        if self.entry_end_date is not None and self.entry_end_date < self.entry_date:
            raise ValueError("entry_end_date must be on or after entry_date")
        return self


class LocationIn(InputModel):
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


class EntryPatch(InputModel):
    title: str | None = None
    body_markdown: str | None = None
    entry_date: date | None = None
    entry_end_date: date | None = None
    # null = go back to the automatic place
    location: LocationIn | None = None
    # null = the diary's time zone
    tz_override: str | None = None
    # Row 148: friends picked with @ while writing, saved with the text or not at all. Taking
    # one off has its own address: nothing in the text does that.
    # At most 10 an entry (services/tags.py, which says so in words); this is only a bound.
    add_tags: Annotated[list[uuid.UUID], Field(max_length=MAX_FRIENDS)] = []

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


# Who an entry is for once it is no longer a draft: everyone in the diary, or only its owner
# and editors ("Just for us").
Audience = Literal["everyone", "us"]


class PublishIn(InputModel):
    audience: Audience = "everyone"
    # The `review_version` of the draft the person read. Left out: published as it is.
    version: Annotated[str, Field(max_length=64)] | None = None


class AudienceIn(InputModel):
    audience: Audience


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
    """For the owner and editors. Viewers get `ViewerEntryOut`, which has only the fields
    named in services/viewer_entry.py: decide there whether a new field is for them too."""

    id: uuid.UUID
    diary_id: uuid.UUID
    entry_date: date
    entry_end_date: date | None
    # How old the child was, as text ("3 years, 2 months"). Never the birth date itself.
    child_age: str | None = None
    title: str | None
    body_markdown: str | None
    flagged_tokens: list[str] | None
    status: str
    created_by: str
    published_at: datetime | None
    deleted_at: datetime | None
    # When an entry in the trash is erased for good. Set by the trash list only.
    erases_at: datetime | None = None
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
    # Row 122: how many reactions and comments. Set by the list, except for drafts.
    talk: TalkCounts | None = None
    # Drafts, for those who may publish them: what this copy says (see publish_entry).
    review_version: str | None = None
    # Row 169: a draft only. Whether it will share itself, and when. Set by the list, GET
    # /entries/{id} and the drafts to review; None everywhere else.
    self_share: SelfShareOut | None = None
    # Row 148: the friends tagged in it.
    tags: list[PersonOut] | None = None
    # The names among them that aren't in the diary, for those who can edit it: GET
    # /entries/{id} and the drafts to review only.
    guests: list[str] | None = None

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
    entry: Entry, diary: Diary, *, can_edit: bool = False, exact_places: bool = False
) -> EntryOut:
    """The API view of *entry*, in *diary*. A pending AI suggestion is shown only to editors.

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
        _photo_out(photo)
        if exact_places
        else _photo_out(photo).model_copy(update={"lat": None, "lon": None})
        for photo in photos_in_order(entry)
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
        child_age=entry_child_age(diary, entry.entry_date, entry.entry_end_date),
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
        tags=[member_out(p) for p in people_in(entry)],
        can_edit=can_edit,
        review_version=review_version(entry) if can_edit and entry.status == "draft" else None,
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _entry_text(entry: Entry) -> str:
    return f"{entry.title or ''}\n{entry.body_markdown or ''}"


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

    # First, so a 403 never tells anyone that an entry they can't see is there.
    if not can_see(role, entry.status):
        raise HTTPException(status_code=404, detail="not_found")

    if require_editor and not may_edit(role):
        raise HTTPException(status_code=403, detail="forbidden")

    return entry, diary, role


TAGGED = "tagged"  # in place of a role: not in the diary, and tagged in this entry (row 148)


async def _entry_to_read(
    entry_id: uuid.UUID, user: User, db: AsyncSession
) -> tuple[Entry, Diary, str | None]:
    """`_get_entry_or_404`, for a friend tagged in the entry too. Only for reading it."""
    try:
        return await _get_entry_or_404(entry_id, user, db)
    except HTTPException as refused:
        diary = await diary_of_tagged(db, entry_id, user)
        if diary is None:
            raise refused from None
    entry = await db.scalar(select(Entry).options(*ENTRY_LOADS).where(Entry.id == entry_id))
    assert entry is not None  # noqa: S101 - its diary was just found through it
    return entry, diary, TAGGED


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


async def _lock_status(db: AsyncSession, entry: Entry) -> None:
    """`lock_live_entry`, and the status as it is now: the other parent may have changed who
    the entry is for since it was read."""
    await lock_live_entry(db, entry.id)
    await db.refresh(entry, ["status"])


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
    diary = result.scalar_one_or_none()
    if diary is None:
        raise HTTPException(status_code=404, detail="not_found")
    entry_result = await db.execute(
        select(Entry)
        .options(
            selectinload(Entry.events),
            selectinload(Entry.rule_matches).selectinload(EntryRuleMatch.rule),
            selectinload(Entry.llm_generations),
            selectinload(Entry.entry_photos).selectinload(EntryPhoto.photo),
            selectinload(Entry.enrichments),
            selectinload(Entry.tag_rows),
        )
        .where(Entry.diary_id == diary_id, Entry.deleted_at.is_not(None))
        .order_by(Entry.deleted_at.desc())
    )
    # Owner-only (the query above checks owner_user_id).
    since = await erasing.erasing_since(db)
    out = []
    for entry in entry_result.scalars():
        item = _entry_out_from_orm(entry, diary, can_edit=True, exact_places=True)
        assert entry.deleted_at is not None  # the query above
        item.erases_at = erasing.erases_at(entry.deleted_at, since)
        out.append(item)
    return out


class AiStatusMapOut(BaseModel):
    entries: dict[str, AiStatus]
    # Row 100: drafts that are new for the caller (services/new_drafts.py). The diary page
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
    # After the statuses: a draft finishing in between shows in both for one poll, never in neither.
    new = (await db.execute(new_drafts(user.id, Diary.id == diary_id))).one_or_none()
    return AiStatusMapOut(
        entries={str(k): v for k, v in statuses.items()}, new_drafts=new.drafts if new else 0
    )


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


@router.get("/diaries/{diary_id}/entries", response_model=list[EntryOut | ViewerEntryOut])
async def list_entries(
    diary_id: uuid.UUID,
    status_filter: str | None = Query(None, alias="status"),
    from_date: date | None = Query(None, alias="from"),
    to_date: date | None = Query(None, alias="to"),
    cursor: uuid.UUID | None = None,
    limit: int = Query(20, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[EntryOut] | list[ViewerEntryOut]:
    diary, role = await _get_diary_or_404(diary_id, user, db)

    q = (
        select(Entry)
        .options(*ENTRY_LOADS)
        .where(Entry.diary_id == diary_id, Entry.deleted_at.is_(None))
    )

    q = q.where(seen_by(role))
    if status_filter == PUBLISHED:
        # "Published" is what isn't a draft: entries just for us are listed with the others.
        q = q.where(Entry.status.in_(FINISHED))
    elif status_filter:
        q = q.where(Entry.status == status_filter)

    if from_date:
        q = q.where(Entry.entry_date >= from_date)
    if to_date:
        q = q.where(Entry.entry_date <= to_date)

    if cursor is not None:
        # Keyset pagination: `cursor` is the id of the last entry on the previous
        # page; return the entries that sort after it.
        last = select(Entry.entry_date, Entry.created_at, Entry.id).where(
            Entry.id == cursor, Entry.diary_id == diary_id, seen_by(role)
        )
        if not may_edit(role):
            # An entry in the trash answers like one made just for us, or one never there.
            last = last.where(Entry.deleted_at.is_(None))
        cursor_row = (await db.execute(last)).one_or_none()
        if cursor_row is None:
            raise HTTPException(status_code=400, detail="invalid_cursor")
        q = q.where(_after_cursor(cursor_row.entry_date, cursor_row.created_at, cursor_row.id))

    q = q.order_by(*ENTRY_TIMELINE_ORDER).limit(limit)

    entries = list((await db.execute(q)).scalars())
    outs = [
        _entry_out_from_orm(e, diary, can_edit=role != "viewer", exact_places=role is None)
        for e in entries
    ]
    counts = await talk_counts(db, [o.id for o in outs if is_finished(o.status)])
    outs = [o.model_copy(update={"talk": counts.get(o.id)}) for o in outs]
    if role == "viewer":
        return [viewer_entry(o) for o in outs]
    statuses = await ai_statuses(db, [o.id for o in outs])
    sharing = await self_share.states(db, diary, [e for e in entries if e.status == "draft"])
    return [
        o.model_copy(
            update={"ai_status": statuses.get(o.id), "self_share": sharing.get(o.id)}
        )
        for o in outs
    ]


@router.post(
    "/diaries/{diary_id}/entries", response_model=EntryOut, status_code=status.HTTP_201_CREATED
)
async def create_entry(
    diary_id: uuid.UUID,
    body: EntryCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> EntryOut:
    return await new_handmade_entry(diary_id, body, user, db)


async def new_handmade_entry(
    diary_id: uuid.UUID,
    body: EntryCreate,
    user: User,
    db: AsyncSession,
    *,
    title_kept_from_ai: bool = False,
) -> EntryOut:
    """*title_kept_from_ai*: the title is the app's own and gives the child's birth date away."""
    diary, role = await _get_diary_or_404(diary_id, user, db)
    if role == "viewer":
        raise HTTPException(status_code=403, detail="forbidden")
    await ensure_diary_writable(db, diary)

    entry = Entry(
        diary_id=diary_id,
        entry_date=body.entry_date,
        entry_end_date=body.entry_end_date,
        title=body.title,
        title_kept_from_ai=body.title if title_kept_from_ai else None,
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
        entry, ["events", "rule_matches", "llm_generations", "entry_photos", "enrichments", "tag_rows"]
    )
    out = _entry_out_from_orm(entry, diary, can_edit=True, exact_places=role is None)
    # Work out its place (home place, for now) so it gets weather (item 24).
    await db.commit()  # so the worker sees the entry
    from app.workers.tasks import queue_location_refresh

    queue_location_refresh(entry.id)
    return out


@router.get("/entries/{entry_id}", response_model=EntryOut | ViewerEntryOut | TaggedEntryOut)
async def get_entry(
    entry_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> EntryOut | ViewerEntryOut | TaggedEntryOut:
    entry, diary, role = await _entry_to_read(entry_id, user, db)
    out = _entry_out_from_orm(
        entry, diary, can_edit=role not in ("viewer", TAGGED), exact_places=role is None
    )
    owner = await db.get_one(User, diary.owner_user_id)
    out.temperature_unit = "C" if owner.temperature_unit == "C" else "F"
    if role == TAGGED:
        return tagged_entry(out, owner)
    if role == "viewer":
        return viewer_entry(out)
    out.guests = (await guests(db, [entry.id], diary, user))[entry.id]
    out.plan = await owner_plan_out(db, diary)
    out.ai_status = (await ai_statuses(db, [entry.id])).get(entry.id)
    if entry.status == "draft":
        out.self_share = (await self_share.states(db, diary, [entry]))[entry.id]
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
    await add_tags(db, entry, user, updates.pop("add_tags", []))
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

    out = _entry_out_from_orm(entry, diary, can_edit=True, exact_places=role is None)
    if refetch_weather:
        await db.commit()  # so the worker sees the change
        from app.workers.tasks import queue_location_refresh

        queue_location_refresh(entry.id, refetch_weather=True)
    return out


@router.get("/entries/{entry_id}/who-can-see", response_model=WhoCanSeeOut)
async def get_who_can_see(
    entry_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> WhoCanSeeOut:
    """For those who can edit the entry (row 152). To anybody else there is no such list."""
    entry, diary, role = await _get_entry_or_404(entry_id, user, db)
    if not may_edit(role):
        raise HTTPException(status_code=404, detail="not_found")
    return await who_can_see(db, entry, diary, user, datetime.now(tz=UTC))


class TagIn(BaseModel):
    user_id: uuid.UUID  # in the body: addresses end up in logs


@router.get("/entries/{entry_id}/taggable", response_model=list[PersonOut])
async def list_taggable(
    entry_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[PersonOut]:
    """The caller's own friends, to pick from (row 148)."""
    await _get_entry_or_404(entry_id, user, db, require_editor=True)
    return [member_out(p) for p in await taggable(db, user)]


@router.post("/entries/{entry_id}/tags", response_model=list[PersonOut])
async def tag_friend(
    entry_id: uuid.UUID,
    body: TagIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[PersonOut]:
    """Tag a friend of the caller's: the entry opens to them while it is published."""
    entry, diary, _ = await _get_entry_or_404(entry_id, user, db, require_editor=True)
    await ensure_diary_writable(db, diary)
    await lock_live_entry(db, entry_id)
    await add_tags(db, entry, user, [body.user_id])
    return [member_out(p) for p in people_in(entry)]


@router.post("/entries/{entry_id}/tags/remove", status_code=status.HTTP_204_NO_CONTENT)
async def untag(
    entry_id: uuid.UUID,
    body: TagIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    """Anyone who can edit the entry takes any tag off; a tagged person, their own. Also in a
    diary that is read-only now, and in the trash, from where the entry would come back open:
    closing it always works. `not_tagged`: there is no such tag, so it is closed already."""
    if body.user_id != user.id:
        diary_id = await db.scalar(select(Entry.diary_id).where(Entry.id == entry_id))
        if diary_id is None:
            raise HTTPException(status_code=404, detail="not_found")
        _, role = await _get_diary_or_404(diary_id, user, db)
        if not may_edit(role):
            await _get_entry_or_404(entry_id, user, db, require_editor=True)
    if not await remove_tag(db, entry_id, body.user_id):
        raise HTTPException(status_code=404, detail="not_tagged")


@router.post("/entries/{entry_id}/publish", response_model=EntryOut)
async def publish_entry(
    entry_id: uuid.UUID,
    body: PublishIn | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> EntryOut:
    """Publish a draft: for everyone in the diary, or just for its owner and editors.

    With the version the person read, a draft that has changed since stays a draft (409).
    An entry that is no longer a draft is returned as it is, so a page that was open before
    someone published it just for us can't show it to everyone. `set_audience` does that.
    """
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
    if is_finished(entry.status):
        return _entry_out_from_orm(entry, diary, can_edit=True, exact_places=role is None)
    if body is not None and body.version is not None and body.version != review_version(entry):
        raise HTTPException(status_code=409, detail="draft_changed")

    # entry_edit_diffs (design/04-llm-integration.md) is not captured yet: the
    # original LLM body is not stored separately, so there is nothing to diff.
    status_now = JUST_US if body is not None and body.audience == "us" else PUBLISHED
    finish_draft(entry, status_now, user.id, datetime.now(tz=UTC))
    out = _entry_out_from_orm(entry, diary, can_edit=True, exact_places=role is None)
    await self_share.forget(db, entry_id)
    return out


@router.put("/entries/{entry_id}/audience", response_model=EntryOut)
async def set_audience(
    entry_id: uuid.UUID,
    body: AudienceIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> EntryOut:
    """Change who an entry is for, after it was published.

    Just for us: it, its photos, comments and notices are gone for everyone else, at once.
    For everyone: it is news to them, as if published now. Comments made meanwhile show.
    """
    entry, diary, role = await _get_entry_or_404(entry_id, user, db, require_editor=True)
    await ensure_diary_writable(db, diary)
    await _lock_status(db, entry)
    if not is_finished(entry.status):
        raise HTTPException(status_code=409, detail="not_published")
    wanted = JUST_US if body.audience == "us" else PUBLISHED
    if entry.status != wanted:
        entry.status = wanted
        if wanted == PUBLISHED:
            entry.published_at = datetime.now(tz=UTC)
            entry.published_by_user_id = user.id
    return _entry_out_from_orm(entry, diary, can_edit=True, exact_places=role is None)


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
    published = is_finished(entry.status)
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
    clear_suggestion(entry)
    return _entry_out_from_orm(entry, diary, can_edit=True, exact_places=role is None)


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
    clear_suggestion(entry)
    return _entry_out_from_orm(entry, diary, can_edit=True, exact_places=role is None)


@router.post("/entries/{entry_id}/unpublish", response_model=EntryOut)
async def unpublish_entry(
    entry_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> EntryOut:
    entry, diary, role = await _get_entry_or_404(entry_id, user, db, require_editor=True)
    await ensure_diary_writable(db, diary)
    await _lock_status(db, entry)
    if entry.status == JUST_US:
        # A draft doesn't remember who it was for: the next Publish would show it to everyone.
        raise HTTPException(status_code=409, detail="just_us")
    entry.status = "draft"
    entry.published_at = None
    out = _entry_out_from_orm(entry, diary, can_edit=True, exact_places=role is None)
    if entry.creation_source == "rule":
        # Taken back: it never shares itself after this (row 169).
        await self_share.stop(db, entry.id, user.id, datetime.now(tz=UTC))
    return out


class SelfSharesOut(BaseModel):
    entries: list[RunningOut]


@router.get("/self-shares", response_model=SelfSharesOut)
async def about_to_be_shared(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> SelfSharesOut:
    """Every draft that shares itself within a day, in the diaries the caller may edit (row
    169): the banner at the top of their pages."""
    return SelfSharesOut(entries=await self_share.running(db, user.id))


@router.post("/entries/{entry_id}/self-share/stop", response_model=SelfShareOut)
async def keep_as_draft(
    entry_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> SelfShareOut:
    """This draft never shares itself (row 169). 409 when it went out a moment before. Also in
    a read-only diary: stopping changes nothing anybody can read."""
    entry, diary, _ = await _get_entry_or_404(entry_id, user, db, require_editor=True)
    await _lock_status(db, entry)
    if is_finished(entry.status):
        raise HTTPException(status_code=409, detail="already_shared")
    await self_share.stop(db, entry_id, user.id, datetime.now(tz=UTC))
    return (await self_share.states(db, diary, [entry]))[entry_id]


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
            selectinload(Entry.tag_rows),
        )
        .where(Entry.id == entry_id)
    )
    entry = result.scalar_one_or_none()
    if entry is None:
        raise HTTPException(status_code=404, detail="not_found")
    diary, role = await _get_diary_or_404(entry.diary_id, user, db, require_owner=False)
    # What is in the trash, too, is only for those who may edit.
    if not may_edit(role) and (entry.deleted_at is not None or not can_see(role, entry.status)):
        raise HTTPException(status_code=404, detail="not_found")
    if not may_edit(role):
        raise HTTPException(status_code=403, detail="forbidden")
    # Also in a read-only diary: it is still erased after 30 days there (Andrew, 2026-12-24).
    # The nightly erasing takes the same lock and looks again under it: this lands first
    # and the entry stays, or it waits and finds the entry gone.
    still_there = await db.execute(
        select(Entry.id).where(Entry.id == entry_id).with_for_update(key_share=True)
    )
    if still_there.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="not_found")
    entry.deleted_at = None
    out = _entry_out_from_orm(entry, diary, can_edit=role != "viewer", exact_places=role is None)
    await self_share.forget(db, entry_id)
    return out


@router.post("/entries/{entry_id}/regenerate", response_model=EntryOut)
@limiter.shared_limit(REGENERATE_LIMIT, scope="regenerate")
async def regenerate_entry(
    request: Request,
    entry_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> EntryOut:
    entry, diary, role = await _get_entry_or_404(entry_id, user, db, require_editor=True)
    await ensure_diary_writable(db, diary)
    owner = await db.get(User, diary.owner_user_id)
    # Rows 112 and 133: the owner's agreement governs the diary. The worker drops the draft without a
    # word, so say it here. `yours`: whether the caller is the one who has to agree.
    if owner is not None and not ai_allowed(owner):
        raise HTTPException(
            status_code=409,
            detail={"code": "ai_agreement_required", "details": {"yours": role is None}},
        )
    # The owner's quota pays for the draft, whoever clicks. The worker is the authority
    # on spending; this is an early 403 so nothing is queued at 0 left.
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
    out = _entry_out_from_orm(entry, diary, can_edit=True, exact_places=role is None)
    out.ai_status = (await ai_statuses(db, [entry.id])).get(entry.id)
    return out
