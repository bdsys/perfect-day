"""Parties (shown to people as "Invitation"): input rules, the Free monthly limit,
role-aware serializers and loaders.

Functions here do not commit; routers do.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel, StringConstraints
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.security import hash_token
from app.core.text import InputModel
from app.models import (
    Diary,
    GuestPhoto,
    GuestPhotoSender,
    Party,
    PartyQuestion,
    PartyRsvp,
    User,
    WishList,
)
from app.services.ai_drafts import _owner_timezone, usage_period
from app.services.friend_sends import sent_to
from app.services.party_polls import (
    PollAnswerIn,
    PollAnswerOut,
    QuestionOut,
    check_poll,
    poll_out,
    questions_out,
    save_poll,
)
from app.services.profile import PersonOut, member_name
from app.services.public_links import active_link, link_expired, link_token
from app.services.sharing import person_name
from app.services.tier import limits_for, tier_limit_error
from app.services.wish_lists import COMING_UP_DAYS, LinkOut, Note, Title, shared_by_name

MAX_RSVPS = 100
FOOD_NOTE_DAYS = 30
MAX_NAME_LENGTH = 60

Place = Annotated[str | None, StringConstraints(strip_whitespace=True, max_length=300)]


class PartyCreate(InputModel):
    title: Title
    party_date: date
    start_time: time
    end_time: time | None = None
    place: Place = None
    address: Place = None
    note: Note = None
    rsvp_by: date | None = None
    wish_list_id: uuid.UUID | None = None
    no_gifts: bool = False


class PartyPatch(InputModel):
    title: Title | None = None
    party_date: date | None = None
    start_time: time | None = None
    end_time: time | None = None
    place: Place = None
    address: Place = None
    note: Note = None
    rsvp_by: date | None = None
    wish_list_id: uuid.UUID | None = None
    no_gifts: bool | None = None


MAX_FOOD_NOTE = 500
MAX_PEOPLE = 20


class RsvpIn(InputModel):
    """An answer. Rules that need their own error code are checked in `check_rsvp`."""

    answer: Literal["yes", "no", "maybe"]
    adults: int = 0
    children: int = 0
    food_note: str | None = None
    # Optional here; the public route requires it (no account behind a guest answer).
    name: str | None = None
    # None keeps the stored answers; a list replaces them (answer "no" clears them).
    poll: list[PollAnswerIn] | None = None


class RsvpOut(BaseModel):
    id: uuid.UUID
    name: str
    signed_in: bool
    answer: str
    adults: int
    children: int
    food_note: str | None
    poll: list[PollAnswerOut]
    updated_at: datetime


class WishListRef(BaseModel):
    id: uuid.UUID
    title: str


class PartyOut(BaseModel):
    id: uuid.UUID
    diary_id: uuid.UUID
    title: str
    party_date: date
    start_time: time
    end_time: time | None
    place: str | None
    address: str | None
    note: str | None
    rsvp_by: date | None
    no_gifts: bool
    status: str
    cancelled: bool
    rsvp_open: bool
    coming: int
    wish_list: WishListRef | None
    my_rsvp: RsvpOut | None
    questions: list[QuestionOut]
    # Managers only: every answer, and the link.
    rsvps: list[RsvpOut] | None = None
    link: LinkOut | None = None
    # Managers only: the friends who were told about it (row 147).
    sent_to: list[PersonOut] | None = None
    # Managers only: guest photos from this invitation still waiting for review.
    guest_photo_count: int | None = None
    # The owner's name as guests see it ("Shared by ..."). Every member gets it, so a
    # viewer's RSVP form can say who sees the food note.
    shared_by: str | None = None


class PartySummaryOut(BaseModel):
    id: uuid.UUID
    diary_id: uuid.UUID
    title: str
    party_date: date
    start_time: time
    status: str
    cancelled: bool


def check_times(start: time, end: time | None) -> None:
    if end is not None and end <= start:
        raise HTTPException(status_code=422, detail="invalid_times")


def coming_count(party: Party) -> int:
    """Adults plus children of every Yes answer. Maybe and No are not counted."""
    return sum(r.adults + r.children for r in party.rsvps if r.answer == "yes")


def rsvp_open(party: Party, diary_tz: str, now: datetime | None = None) -> bool:
    """RSVPs are open until the end of the party day, in the diary's timezone."""
    if party.cancelled_at is not None:
        return False
    now = now or datetime.now(tz=UTC)
    return now.astimezone(ZoneInfo(diary_tz)).date() <= party.party_date


def party_instants(party: Party, diary_tz: str) -> tuple[datetime, datetime | None]:
    """Start and end as UTC instants: the party's wall times in the diary's time zone (row 107,
    for Add to Calendar). check_times keeps the end after the start on the same day."""
    zone = ZoneInfo(diary_tz)
    start = datetime.combine(party.party_date, party.start_time, tzinfo=zone).astimezone(UTC)
    if party.end_time is None:
        return start, None
    end = datetime.combine(party.party_date, party.end_time, tzinfo=zone).astimezone(UTC)
    return start, end


def photos_open(party: Party, diary_tz: str, now: datetime | None = None) -> bool:
    """Guests may send photos from the party's start, in the diary's timezone, until its
    link expires. A draft or cancelled invitation takes none."""
    if party.status != "published" or party.cancelled_at is not None:
        return False
    now = now or datetime.now(tz=UTC)
    start = datetime.combine(party.party_date, party.start_time, tzinfo=ZoneInfo(diary_tz))
    return now >= start and not link_expired(party.party_date, diary_tz, now)


async def ensure_party_allowed(db: AsyncSession, diary: Diary, now: datetime | None = None) -> None:
    """Raise 403 `tier_limit` when the diary owner's plan has no invitation left this month.

    Counts the invitations that exist in the owner's diaries, created this month in
    the owner's timezone, so deleting one frees its slot. Whoever creates it, the
    owner's plan decides. The owner's row is locked first, so two creates cannot
    both take the last slot.
    """
    owner = (
        await db.execute(select(User).where(User.id == diary.owner_user_id).with_for_update())
    ).scalar_one()
    limit = limits_for(owner.subscription_tier).parties_per_month
    if limit is None:
        return
    period = await usage_period(db, owner.id, now)
    tz = await _owner_timezone(db, owner.id)
    year, month = (int(p) for p in period.month.split("-"))
    start = datetime(year, month, 1, tzinfo=tz)
    end = datetime(period.resets_on.year, period.resets_on.month, 1, tzinfo=tz)
    used = (
        await db.execute(
            select(func.count())
            .select_from(Party)
            .join(Diary, Diary.id == Party.diary_id)
            .where(
                Diary.owner_user_id == owner.id,
                Diary.deleted_at.is_(None),
                Party.created_at >= start,
                Party.created_at < end,
            )
        )
    ).scalar_one()
    if used >= limit:
        raise tier_limit_error(
            source="party",
            limit=limit,
            current=used,
            needed=used + 1,
            resets_on=period.resets_on,
        )


_LOAD = (
    selectinload(Party.rsvps).selectinload(PartyRsvp.user),
    selectinload(Party.rsvps).selectinload(PartyRsvp.poll_answers),
    selectinload(Party.questions).selectinload(PartyQuestion.choices),
)


async def load_party(db: AsyncSession, party_id: uuid.UUID, *, lock: bool = False) -> Party:
    """The party with its RSVPs, or 404. `lock` takes FOR UPDATE on the party row."""
    stmt = (
        select(Party)
        .where(Party.id == party_id)
        .options(*_LOAD)
        .execution_options(populate_existing=True)
    )
    if lock:
        stmt = stmt.with_for_update(of=Party)
    party = (await db.execute(stmt)).scalar_one_or_none()
    if party is None:
        raise HTTPException(status_code=404, detail="not_found")
    return party


async def check_attachable(db: AsyncSession, party: Party, wish_list_id: uuid.UUID | None) -> None:
    """The list must be in the party's diary (422) and published (409)."""
    if wish_list_id is None:
        return
    wl = (
        await db.execute(select(WishList).where(WishList.id == wish_list_id))
    ).scalar_one_or_none()
    if wl is None or wl.diary_id != party.diary_id:
        raise HTTPException(status_code=422, detail="wish_list_not_in_diary")
    if wl.status != "published":
        raise HTTPException(status_code=409, detail="wish_list_not_published")


def rsvp_out(r: PartyRsvp, *, show_email: bool) -> RsvpOut:
    """*show_email*: to the diary's owner and to the person themself, instead of no name."""
    signed_in = r.user is not None
    name = r.name or ""
    if r.user is not None:
        name = person_name(r.user) if show_email else member_name(r.user)
    return RsvpOut(
        id=r.id,
        name=name,
        signed_in=signed_in,
        answer=r.answer,
        adults=r.adults,
        children=r.children,
        food_note=r.food_note,
        poll=poll_out(r),
        updated_at=r.updated_at,
    )


async def party_out(
    db: AsyncSession, party: Party, diary: Diary, *, caller: User, manager: bool
) -> PartyOut:
    link = None
    rsvps = None
    guest_photo_count = None
    if manager:
        guest_photo_count = (
            await db.execute(
                select(func.count())
                .select_from(GuestPhoto)
                .join(GuestPhotoSender, GuestPhotoSender.id == GuestPhoto.sender_id)
                .where(GuestPhotoSender.party_id == party.id, GuestPhoto.status == "ready")
            )
        ).scalar_one()
        row = await active_link(db, kind="party", target_id=party.id)
        if row is not None:
            token = link_token(row)
            link = LinkOut(token=token, path=f"/p/{token}")
        is_owner = diary.owner_user_id == caller.id
        rsvps = [rsvp_out(r, show_email=is_owner) for r in party.rsvps]
    wish_list = None
    if party.wish_list_id is not None:
        wl = (
            await db.execute(select(WishList).where(WishList.id == party.wish_list_id))
        ).scalar_one_or_none()
        if wl is not None and (manager or wl.status == "published"):
            wish_list = WishListRef(id=wl.id, title=wl.title)
    mine = next((r for r in party.rsvps if r.user_id == caller.id), None)
    return PartyOut(
        sent_to=await sent_to(db, party) if manager else None,
        id=party.id,
        diary_id=party.diary_id,
        title=party.title,
        party_date=party.party_date,
        start_time=party.start_time,
        end_time=party.end_time,
        place=party.place,
        address=party.address,
        note=party.note,
        rsvp_by=party.rsvp_by,
        no_gifts=party.no_gifts,
        status=party.status,
        cancelled=party.cancelled_at is not None,
        rsvp_open=rsvp_open(party, diary.timezone),
        coming=coming_count(party),
        wish_list=wish_list,
        my_rsvp=rsvp_out(mine, show_email=True) if mine is not None else None,
        questions=questions_out(party),
        rsvps=rsvps,
        link=link,
        guest_photo_count=guest_photo_count,
        shared_by=await shared_by_name(db, party.diary_id),
    )


def check_rsvp(body: RsvpIn, *, need_name: bool) -> tuple[str | None, str | None]:
    """Validate an answer. Returns the cleaned (name, food_note); 422 on a broken rule."""
    for n in (body.adults, body.children):
        if not 0 <= n <= MAX_PEOPLE:
            raise HTTPException(status_code=422, detail="invalid_rsvp")
    if body.answer == "yes" and body.adults + body.children < 1:
        raise HTTPException(status_code=422, detail="invalid_rsvp")
    food = (body.food_note or "").strip() or None
    if food is not None and len(food) > MAX_FOOD_NOTE:
        raise HTTPException(status_code=422, detail="invalid_rsvp")
    name = None
    if body.name is not None or need_name:
        name = (body.name or "").strip()
        if not 1 <= len(name) <= MAX_NAME_LENGTH:
            raise HTTPException(status_code=422, detail="invalid_name")
    return name, food


async def upsert_rsvp(
    db: AsyncSession,
    party: Party,
    diary: Diary,
    body: RsvpIn,
    *,
    user: User | None = None,
    secret: str | None = None,
    now: datetime | None = None,
) -> tuple[PartyRsvp, str | None]:
    """Create or change an answer. Returns the row and, for a new guest answer, its secret.

    The party row is locked before counting, so two answers cannot both take the
    last of the MAX_RSVPS places. Does not commit.
    """
    name, food = check_rsvp(body, need_name=user is None and secret is None)
    locked = await load_party(db, party.id, lock=True)
    if not rsvp_open(locked, diary.timezone, now):
        raise HTTPException(status_code=409, detail="rsvp_closed")
    poll_rows = check_poll(locked, body.poll) if body.poll is not None else None
    existing: PartyRsvp | None = None
    if user is not None:
        existing = next((r for r in locked.rsvps if r.user_id == user.id), None)
    elif secret is not None:
        digest = hash_token(secret)
        existing = next((r for r in locked.rsvps if r.secret_hash == digest), None)
        if existing is None:
            raise HTTPException(status_code=404, detail="rsvp_not_found")
    new_secret: str | None = None
    if existing is None:
        if len(locked.rsvps) >= MAX_RSVPS:
            raise HTTPException(status_code=409, detail="party_full")
        existing = PartyRsvp(party=locked, poll_answers=[])
        if user is not None:
            existing.user_id = user.id
        else:
            new_secret = secrets.token_urlsafe(24)
            existing.secret_hash = hash_token(new_secret)
            existing.name = name
        db.add(existing)
    elif user is None and name is not None:
        existing.name = name
    existing.answer = body.answer
    existing.adults = body.adults
    existing.children = body.children
    existing.food_note = food
    await db.flush()
    if body.answer == "no":
        await save_poll(db, existing, [])
    elif poll_rows is not None:
        await save_poll(db, existing, poll_rows)
    return existing, new_secret


async def delete_rsvp(
    db: AsyncSession,
    party: Party,
    *,
    user: User | None = None,
    secret: str | None = None,
    rsvp_id: uuid.UUID | None = None,
) -> None:
    """Delete an answer: any one by `rsvp_id` (the router checks the caller manages the
    party), else the caller's own by user or secret. 404 `rsvp_not_found` otherwise."""
    stmt = delete(PartyRsvp).where(PartyRsvp.party_id == party.id)
    if rsvp_id is not None:
        stmt = stmt.where(PartyRsvp.id == rsvp_id)
    elif user is not None:
        stmt = stmt.where(PartyRsvp.user_id == user.id)
    elif secret is not None:
        stmt = stmt.where(PartyRsvp.secret_hash == hash_token(secret))
    else:
        raise HTTPException(status_code=404, detail="rsvp_not_found")
    deleted = (await db.execute(stmt.returning(PartyRsvp.id))).first()
    if deleted is None:
        raise HTTPException(status_code=404, detail="rsvp_not_found")


async def coming_up_parties(
    db: AsyncSession, diary: Diary, now: datetime | None = None
) -> list[Party]:
    """Published parties dated today..today+42 days in the diary's timezone, cancelled
    ones included, soonest first."""
    now = now or datetime.now(tz=UTC)
    today = now.astimezone(ZoneInfo(diary.timezone)).date()
    rows = await db.execute(
        select(Party)
        .where(
            Party.diary_id == diary.id,
            Party.status == "published",
            Party.party_date >= today,
            Party.party_date <= today + timedelta(days=COMING_UP_DAYS),
        )
        .order_by(Party.party_date, Party.start_time, Party.created_at)
    )
    return list(rows.scalars())


async def clear_old_food_notes(db: AsyncSession, now: datetime | None = None) -> int:
    """Set food notes to NULL once the diary's local date is past party_date + 30 days.

    Names and headcounts stay. Returns the rows changed. Does not commit.
    """
    now = now or datetime.now(tz=UTC)
    # A diary's local date is at most one day ahead of UTC, so anything it could have
    # expired is older than this; the exact test is per diary below.
    cutoff = now.astimezone(UTC).date() - timedelta(days=FOOD_NOTE_DAYS - 1)
    rows = (
        await db.execute(
            select(PartyRsvp.id, Party.party_date, Diary.timezone)
            .join(Party, Party.id == PartyRsvp.party_id)
            .join(Diary, Diary.id == Party.diary_id)
            .where(PartyRsvp.food_note.is_not(None), Party.party_date < cutoff)
        )
    ).all()
    due = [
        rid
        for rid, party_date, tz in rows
        if now.astimezone(ZoneInfo(tz)).date() > party_date + timedelta(days=FOOD_NOTE_DAYS)
    ]
    if not due:
        return 0
    result = await db.execute(update(PartyRsvp).where(PartyRsvp.id.in_(due)).values(food_note=None))
    return result.rowcount  # type: ignore[attr-defined]
