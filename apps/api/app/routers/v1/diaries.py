from __future__ import annotations

import re
import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal

import pytz
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import AfterValidator, BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import deletion_state, get_current_user
from app.core.database import get_db
from app.core.text import InputModel
from app.models import AuditLog, Diary, DiaryPermission, ScanJob, User
from app.services import erasing
from app.services.child_age import birth_date_problem
from app.services.diary_slugs import unique_slug
from app.services.feed import new_counts, new_photos
from app.services.guest_photos import GuestPhotosWaitingOut, waiting_for_diaries
from app.services.name_rule import sync_name_rule
from app.services.new_talk import NewTalkOut, new_on_own_entries
from app.services.plan_view import OwnerPlanOut, owner_plan_out
from app.services.profile import PersonOut, member_name, member_out
from app.services.read_only import ensure_diary_writable
from app.services.sharing import effective_role, people_counts
from app.services.special_days import forget_skipped_birthdays
from app.services.tier import limits_for, tier_limit_error
from app.services.viewer_diary import EditorDiaryOut, ViewerDiaryOut, shared_diary

router = APIRouter(prefix="/diaries", tags=["diaries"])


def _slugify(name: str) -> str:
    slug = name.lower().strip()
    slug = re.sub(r"[^a-z0-9]+", "-", slug)
    return slug.strip("-")[:80] or "diary"


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


def _valid_timezone(v: str) -> str:
    # Workers resolve this with pytz on every event; an unknown name would fail
    # every scan for the diary, so reject it at the door.
    if v not in pytz.all_timezones_set:
        raise ValueError("unknown IANA timezone")
    return v


SubjectRelation = Literal["self", "child", "family", "other_person"]
VoiceOverride = Literal["first_singular", "first_plural", "second", "third"]
Timezone = Annotated[str, AfterValidator(_valid_timezone)]
DiaryName = Annotated[str, Field(min_length=1, max_length=200)]
# Beat dispatches due scans every 5 minutes, so anything lower buys nothing.
ScanIntervalMinutes = Annotated[int, Field(ge=5, le=10080)]


class DiaryCreate(InputModel):
    name: DiaryName
    timezone: Timezone
    subject_name: Annotated[str, Field(max_length=200)] | None = None
    subject_relation: SubjectRelation = "self"
    birth_date: date | None = None  # only for a diary about a child
    voice_override: VoiceOverride | None = None
    tone_hint: Annotated[str, Field(min_length=1, max_length=500)] = "warm, narrative"
    scan_interval_minutes: ScanIntervalMinutes = 60
    # False: the name rule is made, but off. Ignored when the name gives no rule.
    name_rule_enabled: bool = True


class DiaryPatch(InputModel):
    name: DiaryName | None = None
    slug: Annotated[str, Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=80)] | None = None
    subject_name: Annotated[str, Field(max_length=200)] | None = None
    subject_relation: SubjectRelation | None = None
    birth_date: date | None = None  # only for a diary about a child
    voice_override: VoiceOverride | None = None
    tone_hint: Annotated[str, Field(min_length=1, max_length=500)] | None = None
    timezone: Timezone | None = None
    scan_interval_minutes: ScanIntervalMinutes | None = None
    scan_enabled: bool | None = None
    notifications_muted: bool | None = None
    lat: Annotated[float | None, Field(ge=-90, le=90)] = None
    lon: Annotated[float | None, Field(ge=-180, le=180)] = None
    # The home place's name, from the city search (item 24).
    location_name: Annotated[str, Field(max_length=200)] | None = None


class PeopleOut(BaseModel):
    used: int  # members plus pending invitations
    limit: int | None  # the owner's plan limit; None means unlimited


class DeletionNoticeOut(BaseModel):
    owner_name: str
    deletes_on: datetime
    becomes_yours: bool  # the caller is the person the owner chose to receive the diary
    goes_to_name: str | None = None  # who the owner chose to receive it, if anyone


class _DiaryFields(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    timezone: str
    subject_name: str | None
    subject_relation: str
    birth_date: date | None = None  # owner only: members get each entry's child_age
    voice_override: str | None
    tone_hint: str
    scan_enabled: bool
    scan_interval_minutes: int
    lat: float | None = None
    lon: float | None = None
    location_name: str | None = None
    deleted_at: datetime | None
    hard_delete_after: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


class DiaryOut(_DiaryFields):
    """For the owner. Editors and viewers get `EditorDiaryOut` and `ViewerDiaryOut`, which have
    only the fields named in services/viewer_diary.py: decide there who else gets a new field."""

    plan: OwnerPlanOut | None = None  # the owner's plan; set on GET /diaries/{id} only
    # No defaults: a response built without them must fail, not claim ownership.
    role: Literal["owner", "editor", "viewer"]  # the caller's effective role
    owner_name: str
    owner: PersonOut | None = None  # members only (row 121)
    new_entries: int | None = None  # members only: published since they last looked
    new_photos: int | None = None  # members only: added since then to entries they had seen
    people: PeopleOut | None = None  # owner only
    # Owner only (row 122): by others, since the owner last opened the diary.
    new_comments: int | None = None
    new_reactions: int | None = None
    deletion_notice: DeletionNoticeOut | None = None  # members only
    # Photos from guests waiting for review: owner and editors, and only when some are.
    guest_photos: GuestPhotosWaitingOut | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _get_diary_or_404(
    diary_id: uuid.UUID,
    user: User,
    db: AsyncSession,
    require_owner: bool = False,
) -> tuple[Diary, str | None]:
    """Return (diary, role) or raise 404. role is None for owner, else the effective role."""
    result = await db.execute(select(Diary).where(Diary.id == diary_id, Diary.deleted_at.is_(None)))
    diary = result.scalar_one_or_none()
    if diary is None:
        raise HTTPException(status_code=404, detail="not_found")

    if diary.owner_user_id == user.id:
        if require_owner:
            return diary, None
        return diary, None

    # Check permissions
    perm_result = await db.execute(
        select(DiaryPermission).where(
            DiaryPermission.diary_id == diary_id,
            DiaryPermission.user_id == user.id,
        )
    )
    perm = perm_result.scalar_one_or_none()
    if perm is None:
        raise HTTPException(status_code=404, detail="not_found")
    if require_owner:
        raise HTTPException(status_code=403, detail="forbidden")
    # An editor whose owner is off the Family plan acts as a viewer; the stored role is kept.
    owner_tier = (
        await db.execute(select(User.subscription_tier).where(User.id == diary.owner_user_id))
    ).scalar_one_or_none()
    return diary, effective_role(perm.role, owner_tier or "free")


def _diary_out(
    diary: Diary,
    *,
    role: Literal["owner", "editor", "viewer"],
    owner: User,
    caller: User,
    people: PeopleOut | None = None,
    goes_to: User | None = None,
) -> DiaryOut:
    """Serialize a diary for `caller`. Home coordinates go to the owner only (TR-20),
    like photo and entry coordinates (S-12), and so does the child's birth date. What else
    others don't get is left out by `shared_diary`.

    `role` is the caller's effective role. People counts go to the owner, the
    deletion notice to members.
    """
    fields = _DiaryFields.model_validate(diary).model_dump()
    is_owner = role == "owner"
    if not is_owner:
        fields["lat"] = None
        fields["lon"] = None
        fields["birth_date"] = None
    out = DiaryOut(
        **fields, role=role, owner_name=member_name(owner), people=people if is_owner else None
    )
    if not is_owner and deletion_state(owner) == "pending":
        deadline = owner.hard_delete_after
        if deadline is None:
            raise RuntimeError("pending deletion without a deadline")
        out.deletion_notice = DeletionNoticeOut(
            owner_name=out.owner_name,
            deletes_on=deadline,
            becomes_yours=diary.handover_to_user_id == caller.id,
            goes_to_name=member_name(goes_to) if goes_to is not None else None,
        )
    return out


async def _diaries_out(
    db: AsyncSession, diaries: list[Diary], user: User, roles: dict[uuid.UUID, str] | None = None
) -> list[DiaryOut]:
    """Serialize diaries for `user` with owners and people counts loaded in bulk.

    `roles` holds the role for each diary the user does not own.
    """
    owner_ids = {d.owner_user_id for d in diaries}
    owners = {
        u.id: u for u in (await db.execute(select(User).where(User.id.in_(owner_ids)))).scalars()
    }
    counts = await people_counts(db, [d.id for d in diaries if d.owner_user_id == user.id])
    recipient_ids = {d.handover_to_user_id for d in diaries if d.handover_to_user_id is not None}
    recipients = (
        {
            u.id: u
            for u in (await db.execute(select(User).where(User.id.in_(recipient_ids)))).scalars()
        }
        if recipient_ids
        else {}
    )
    roles = roles or {}
    managed = [
        d
        for d in diaries
        if d.owner_user_id == user.id
        or effective_role(roles.get(d.id, "viewer"), owners[d.owner_user_id].subscription_tier)
        == "editor"
    ]
    waiting = await waiting_for_diaries(db, managed)
    is_member = any(d.owner_user_id != user.id for d in diaries)
    now = datetime.now(UTC)
    new = await new_counts(db, user.id, now) if is_member else {}
    photos: dict[uuid.UUID, int] = defaultdict(int)
    for added in await new_photos(db, user.id, now) if is_member else []:
        photos[added.diary_id] += added.count
    is_owner = any(d.owner_user_id == user.id for d in diaries)
    talk: dict[uuid.UUID, list[NewTalkOut]] = defaultdict(list)
    for entry in await new_on_own_entries(db, user) if is_owner else []:
        talk[entry.diary_id].append(entry)
    result = []
    for d in diaries:
        owner = owners[d.owner_user_id]
        if d.owner_user_id == user.id:
            limit = limits_for(owner.subscription_tier).people_per_diary
            result.append(
                _diary_out(
                    d,
                    role="owner",
                    owner=owner,
                    caller=user,
                    people=PeopleOut(used=counts[d.id], limit=limit),
                )
            )
        else:
            role = effective_role(roles.get(d.id, "viewer"), owner.subscription_tier)
            result.append(
                _diary_out(
                    d,
                    role=role,
                    owner=owner,
                    caller=user,
                    goes_to=recipients.get(d.handover_to_user_id)
                    if d.handover_to_user_id
                    else None,
                )
            )
    for d, out in zip(diaries, result, strict=True):
        out.guest_photos = waiting.get(out.id)
        if out.role != "owner":
            out.owner = member_out(owners[d.owner_user_id])
            out.new_entries = new.get(out.id, 0)
            out.new_photos = photos.get(out.id, 0)
        else:
            out.new_comments = sum(e.comments for e in talk[out.id])
            out.new_reactions = sum(e.reactions for e in talk[out.id])
    return result


# Columns a PATCH may set to NULL. An explicit null for any other field is
# ignored, because those columns are NOT NULL.
_CLEARABLE_DIARY_FIELDS = frozenset(
    {"lat", "lon", "location_name", "voice_override", "subject_name", "birth_date"}
)
_HOME_PLACE_FIELDS = ("lat", "lon", "location_name")
_NAME_FIELDS = ("subject_name", "subject_relation")  # what the name rule follows


def _diary_updates(body: DiaryPatch) -> dict:
    """Fields to write for a PATCH: everything sent, minus nulls for required columns."""
    return {
        field: value
        for field, value in body.model_dump(exclude_unset=True).items()
        if value is not None or field in _CLEARABLE_DIARY_FIELDS
    }


def _check_birth_date(born: date | None, relation: str, tz: str) -> None:
    """422 for a birth date the diary can't have. Never puts the date in the error."""
    if born is None:
        return
    if relation != "child":
        raise HTTPException(status_code=422, detail="birth_date_needs_child")
    problem = birth_date_problem(born, datetime.now(pytz.timezone(tz)).date())
    if problem:
        raise HTTPException(status_code=422, detail=problem)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("", response_model=list[DiaryOut | EditorDiaryOut | ViewerDiaryOut])
async def list_diaries(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[DiaryOut | EditorDiaryOut | ViewerDiaryOut]:
    owned = await db.execute(
        select(Diary)
        .where(Diary.owner_user_id == user.id, Diary.deleted_at.is_(None))
        .order_by(func.lower(Diary.name), Diary.id)
    )
    shared = await db.execute(
        select(Diary, DiaryPermission.role)
        .join(DiaryPermission, DiaryPermission.diary_id == Diary.id)
        .where(DiaryPermission.user_id == user.id, Diary.deleted_at.is_(None))
        .order_by(func.lower(Diary.name), Diary.id)
    )
    shared_rows = shared.all()
    roles = {d.id: role for d, role in shared_rows}
    diaries = [*owned.scalars(), *(d for d, _ in shared_rows)]
    outs = await _diaries_out(db, diaries, user, roles)
    return [shared_diary(o) for o in outs]


@router.post("", response_model=DiaryOut, status_code=status.HTTP_201_CREATED)
async def create_diary(
    body: DiaryCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> DiaryOut:
    _check_birth_date(body.birth_date, body.subject_relation, body.timezone)
    limit = limits_for(user.subscription_tier).diaries

    # Advisory lock to prevent check-then-create race. The key is derived in
    # Postgres: Python's hash() of a str is salted per process, so two API
    # workers would compute different keys and never contend.
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:uid))").bindparams(uid=str(user.id))
    )
    count_result = await db.execute(
        select(func.count())
        .select_from(Diary)
        .where(Diary.owner_user_id == user.id, Diary.deleted_at.is_(None))
    )
    current = count_result.scalar_one()
    if current >= limit:
        raise tier_limit_error(source="diary", limit=limit, current=current, needed=current + 1)

    slug = await unique_slug(db, user.id, _slugify(body.name))

    diary = Diary(
        owner_user_id=user.id,
        name=body.name,
        slug=slug,
        timezone=body.timezone,
        subject_name=body.subject_name,
        subject_relation=body.subject_relation,
        birth_date=body.birth_date,
        voice_override=body.voice_override,
        tone_hint=body.tone_hint,
        scan_interval_minutes=body.scan_interval_minutes,
    )
    db.add(diary)
    await db.flush()

    # Create 1:1 scan job
    db.add(ScanJob(diary_id=diary.id))
    await sync_name_rule(db, diary, enabled=body.name_rule_enabled)
    await db.refresh(diary)
    # Commit before returning so the row is visible to concurrent requests that
    # receive this response and immediately issue follow-up calls (e.g. DELETE).
    await db.commit()
    return (await _diaries_out(db, [diary], user))[0]


@router.get("/trash", response_model=list[DiaryOut])
async def list_deleted_diaries(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[DiaryOut]:
    result = await db.execute(
        select(Diary)
        .where(
            Diary.owner_user_id == user.id,
            Diary.deleted_at.is_not(None),
            Diary.hard_delete_after > datetime.now(tz=UTC),
        )
        .order_by(Diary.hard_delete_after.asc())
    )
    return await _diaries_out(db, list(result.scalars()), user)


@router.get("/{diary_id}", response_model=DiaryOut | EditorDiaryOut | ViewerDiaryOut)
async def get_diary(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> DiaryOut | EditorDiaryOut | ViewerDiaryOut:
    diary, role = await _get_diary_or_404(diary_id, user, db)
    out = (await _diaries_out(db, [diary], user, {diary.id: role} if role else None))[0]
    if out.role != "viewer":
        out.plan = await owner_plan_out(db, diary)
    return shared_diary(out)


@router.patch("/{diary_id}", response_model=DiaryOut)
async def patch_diary(
    diary_id: uuid.UUID,
    body: DiaryPatch,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> DiaryOut:
    diary, _ = await _get_diary_or_404(diary_id, user, db, require_owner=True)
    await ensure_diary_writable(db, diary)

    home_before = tuple(getattr(diary, f) for f in _HOME_PLACE_FIELDS)
    born_before = diary.birth_date
    for field, value in _diary_updates(body).items():
        setattr(diary, field, value)

    _check_birth_date(body.birth_date, diary.subject_relation, diary.timezone)
    if diary.subject_relation != "child":
        diary.birth_date = None  # nothing uses it any more, so it isn't kept

    # A home place has both coordinates or neither; without them it has no name.
    if (diary.lat is None) != (diary.lon is None):
        raise HTTPException(status_code=422, detail="incomplete_location")
    if diary.lat is None:
        diary.location_name = None
    if diary.birth_date != born_before:
        await forget_skipped_birthdays(db, diary_id)

    # Sent is enough, changed or not: the release before the name rule can leave a diary
    # whose rule is missing or behind, and its next settings save puts that right.
    name_sent = not body.model_fields_set.isdisjoint(_NAME_FIELDS)
    await db.flush()
    # Row lock when the name was sent, so name saves reach the rule one at a time, each with
    # the name as it now is. A save that changes nothing takes no lock by itself.
    await db.refresh(diary, with_for_update={"key_share": True} if name_sent else None)
    if name_sent and await sync_name_rule(db, diary):
        await db.commit()  # so the worker sees it
        from app.workers.tasks import run_name_rule_task

        try:
            run_name_rule_task.delay(str(diary.id))
        except Exception:
            import logging

            logging.getLogger(__name__).exception("run_name_rule_queue_failed diary=%s", diary.id)
    if tuple(getattr(diary, f) for f in _HOME_PLACE_FIELDS) != home_before:
        # Entries without a place of their own follow the home place (item 24).
        await db.commit()  # so the worker sees it; sessions keep objects loaded on commit
        from app.workers.tasks import refresh_diary_locations

        try:
            refresh_diary_locations.delay(str(diary.id))
        except Exception:
            import logging

            logging.getLogger(__name__).exception(
                "refresh_diary_locations_queue_failed diary=%s", diary.id
            )
    return (await _diaries_out(db, [diary], user))[0]


@router.delete("/{diary_id}", response_model=DiaryOut)
async def delete_diary(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> DiaryOut:
    diary, _ = await _get_diary_or_404(diary_id, user, db, require_owner=True)
    now = datetime.now(tz=UTC)
    diary.deleted_at = now
    diary.hard_delete_after = now + timedelta(days=30)
    diary.scan_enabled = False
    db.add(
        AuditLog(user_id=user.id, action="diary.delete", target_type="diary", target_id=diary.id)
    )
    return (await _diaries_out(db, [diary], user))[0]


@router.post("/{diary_id}/restore", response_model=DiaryOut)
async def restore_diary(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> DiaryOut:
    # Fetch even soft-deleted diaries for restore. Locked, as the hourly hard delete locks
    # it: a restore lands before the deadline or is refused, never saved and then erased.
    result = await db.execute(
        select(Diary)
        .where(Diary.id == diary_id, Diary.owner_user_id == user.id)
        .with_for_update(key_share=True)
    )
    diary = result.scalar_one_or_none()
    if diary is None:
        raise HTTPException(status_code=404, detail="not_found")
    if diary.hard_delete_after and diary.hard_delete_after <= datetime.now(tz=UTC):
        raise HTTPException(status_code=410, detail="grace_period_expired")
    # Check tier limit before restoring
    limit = limits_for(user.subscription_tier).diaries
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:uid))").bindparams(uid=str(user.id))
    )
    count_result = await db.execute(
        select(func.count())
        .select_from(Diary)
        .where(Diary.owner_user_id == user.id, Diary.deleted_at.is_(None))
    )
    current = count_result.scalar_one()
    if current >= limit:
        raise tier_limit_error(source="diary", limit=limit, current=current, needed=current + 1)
    # If the slug is now taken by another of the owner's diaries, assign a new unique one
    diary.slug = await unique_slug(db, user.id, diary.slug, exclude_diary_id=diary_id)
    diary.deleted_at = None
    diary.hard_delete_after = None
    diary.scan_enabled = True
    await db.flush()
    await erasing.give_trash_time(db, diary.id, datetime.now(tz=UTC))
    # A diary in the trash when migration 0027 ran has no name rule yet. The next
    # scan chooses its past events.
    await sync_name_rule(db, diary)
    return (await _diaries_out(db, [diary], user))[0]
