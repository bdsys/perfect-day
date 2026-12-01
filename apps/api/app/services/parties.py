"""Parties (shown to people as "Invitation"): input rules, the Free monthly limit,
role-aware serializers and loaders.

Functions here do not commit; routers do.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Diary, Party, PartyRsvp, User, WishList
from app.services.ai_drafts import _owner_timezone, usage_period
from app.services.public_links import active_link, link_token
from app.services.sharing import person_name
from app.services.tier import limits_for, tier_limit_error
from app.services.wish_lists import LinkOut, Note, Title, shared_by_name

MAX_RSVPS = 100
FOOD_NOTE_DAYS = 30
MAX_NAME_LENGTH = 60

Place = Annotated[str | None, StringConstraints(strip_whitespace=True, max_length=300)]


class PartyCreate(BaseModel):
    title: Title
    party_date: date
    start_time: time
    end_time: time | None = None
    place: Place = None
    note: Note = None
    rsvp_by: date | None = None
    wish_list_id: uuid.UUID | None = None
    no_gifts: bool = False


class PartyPatch(BaseModel):
    title: Title | None = None
    party_date: date | None = None
    start_time: time | None = None
    end_time: time | None = None
    place: Place = None
    note: Note = None
    rsvp_by: date | None = None
    wish_list_id: uuid.UUID | None = None
    no_gifts: bool | None = None


class RsvpOut(BaseModel):
    id: uuid.UUID
    name: str
    signed_in: bool
    answer: str
    adults: int
    children: int
    food_note: str | None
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
    note: str | None
    rsvp_by: date | None
    no_gifts: bool
    status: str
    cancelled: bool
    rsvp_open: bool
    coming: int
    wish_list: WishListRef | None
    my_rsvp: RsvpOut | None
    # Managers only: every answer, and the link.
    rsvps: list[RsvpOut] | None = None
    link: LinkOut | None = None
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


_LOAD = (selectinload(Party.rsvps).selectinload(PartyRsvp.user),)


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


def rsvp_out(r: PartyRsvp) -> RsvpOut:
    signed_in = r.user is not None
    name = person_name(r.user) if r.user is not None else (r.name or "")
    return RsvpOut(
        id=r.id,
        name=name,
        signed_in=signed_in,
        answer=r.answer,
        adults=r.adults,
        children=r.children,
        food_note=r.food_note,
        updated_at=r.updated_at,
    )


async def party_out(
    db: AsyncSession, party: Party, diary: Diary, *, caller: User, manager: bool
) -> PartyOut:
    link = None
    rsvps = None
    if manager:
        row = await active_link(db, kind="party", target_id=party.id)
        if row is not None:
            token = link_token(row)
            link = LinkOut(token=token, path=f"/p/{token}")
        rsvps = [rsvp_out(r) for r in party.rsvps]
    wish_list = None
    if party.wish_list_id is not None:
        wl = (
            await db.execute(select(WishList).where(WishList.id == party.wish_list_id))
        ).scalar_one_or_none()
        if wl is not None and (manager or wl.status == "published"):
            wish_list = WishListRef(id=wl.id, title=wl.title)
    mine = next((r for r in party.rsvps if r.user_id == caller.id), None)
    return PartyOut(
        id=party.id,
        diary_id=party.diary_id,
        title=party.title,
        party_date=party.party_date,
        start_time=party.start_time,
        end_time=party.end_time,
        place=party.place,
        note=party.note,
        rsvp_by=party.rsvp_by,
        no_gifts=party.no_gifts,
        status=party.status,
        cancelled=party.cancelled_at is not None,
        rsvp_open=rsvp_open(party, diary.timezone),
        coming=coming_count(party),
        wish_list=wish_list,
        my_rsvp=rsvp_out(mine) if mine is not None else None,
        rsvps=rsvps,
        link=link,
        shared_by=await shared_by_name(db, party.diary_id),
    )
