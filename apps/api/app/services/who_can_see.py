"""Who can see an entry, and who from outside can see any of a diary (row 152). Reads only:
what these lists say is decided by `entry_access` and written by `services/tags.py`.

The owner sees names. An editor gets the owner's name, how many others there are, and the
names they get elsewhere today: who is in a diary is only the owner's to see.
Design: docs/superpowers/specs/2026-12-28-who-can-see-design.md.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta

from pydantic import BaseModel
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Diary,
    DiaryPermission,
    Entry,
    EntryTag,
    Invitation,
    PhotoShare,
    PhotoShareItem,
    PublicLink,
    User,
)
from app.services.entry_access import PUBLISHED
from app.services.photo_shares import SHARE_DAYS
from app.services.profile import PersonOut, member_name, member_out
from app.services.sharing import effective_role


class InDiaryOut(BaseModel):
    person: PersonOut
    can_edit: bool


class OutsideOut(BaseModel):
    """Tagged in the entry, and not in the diary."""

    person: PersonOut
    tagged_by: str | None  # None: not the caller's to know, or their account is gone
    by_you: bool
    can_see_now: bool  # `entry_access.tagged_in`


class SentOut(BaseModel):
    """Photos of the entry that left it: the person's own copies, or a link nobody opened."""

    name: str | None
    photos: int
    share_id: uuid.UUID | None  # of an unopened link, to turn it off


class WhoCanSeeOut(BaseModel):
    status: str
    owner: PersonOut
    # Who can open it now, the caller included. None unless it is published: how many
    # editors a diary has isn't an editor's to know.
    people: int | None
    members: list[InDiaryOut] | None  # the owner only
    others: int  # in the diary, besides its owner and the caller
    invited: int  # the owner only
    outside: list[OutsideOut]
    sent: list[SentOut]


# Somebody whose account is being deleted can't open anything.
_HERE = and_(User.deleted_at.is_(None), User.hard_delete_after.is_(None))


async def _members(db: AsyncSession, diary: Diary, owner: User) -> list[tuple[User, bool]]:
    rows = await db.execute(
        select(User, DiaryPermission.role)
        .join(DiaryPermission, DiaryPermission.user_id == User.id)
        .where(DiaryPermission.diary_id == diary.id, _HERE)
        .order_by(func.lower(User.display_name), User.id)
    )
    tier = owner.subscription_tier
    return [(person, effective_role(role, tier) == "editor") for person, role in rows]


def _in_diary(diary: Diary):
    """User ids, of an account being deleted too: it is no news from outside."""
    return select(DiaryPermission.user_id).where(DiaryPermission.diary_id == diary.id)


async def _outside(
    db: AsyncSession, entry: Entry, diary: Diary, owner: User, caller: User
) -> list[OutsideOut]:
    rows = (
        await db.execute(
            select(User, EntryTag.tagged_by_user_id)
            .join(EntryTag, EntryTag.user_id == User.id)
            .where(
                EntryTag.entry_id == entry.id,
                User.id != diary.owner_user_id,
                User.id.not_in(_in_diary(diary)),
                _HERE,
            )
            .order_by(EntryTag.created_at, EntryTag.user_id)
        )
    ).all()
    makers = {by for _, by in rows if by is not None}
    if caller.id != owner.id:
        makers &= {caller.id, owner.id}  # another editor's name is only the owner's to see
    names = {
        u.id: member_name(u) for u in await db.scalars(select(User).where(User.id.in_(makers)))
    }
    return [
        OutsideOut(
            person=member_out(person),
            tagged_by=names.get(by),
            by_you=by == caller.id,
            can_see_now=entry.status == PUBLISHED and owner.deleted_at is None,
        )
        for person, by in rows
    ]


async def _sent(
    db: AsyncSession, entry: Entry, owner: User, caller: User, now: datetime
) -> list[SentOut]:
    mine = select(PhotoShare.id).where(PhotoShare.entry_id == entry.id)
    if caller.id != owner.id:
        # What `list_photo_shares` shows an editor, and what they sent themself.
        mine = mine.where(
            or_(
                PhotoShare.created_by_user_id == caller.id,
                PhotoShare.created_at > now - timedelta(days=SHARE_DAYS),
            )
        )
    # One erased since has no id any more; the person's copy is still there.
    photos = func.count(PhotoShareItem.photo_id.distinct()) + func.count().filter(
        PhotoShareItem.photo_id.is_(None)
    )
    taken = await db.execute(
        select(User, photos)
        .select_from(PhotoShare)
        .join(PhotoShareItem, PhotoShareItem.share_id == PhotoShare.id)
        .outerjoin(User, User.id == PhotoShare.claimed_by_user_id)
        .where(PhotoShare.id.in_(mine), PhotoShare.claimed_at.is_not(None))
        .group_by(User.id)
        .order_by(func.lower(User.display_name).nulls_last(), User.id)
    )
    waiting = await db.execute(
        select(PhotoShare.id, photos)
        .join(PhotoShareItem, PhotoShareItem.share_id == PhotoShare.id)
        .join(
            PublicLink,
            and_(PublicLink.kind == "photo_share", PublicLink.target_id == PhotoShare.id),
        )
        .where(
            PhotoShare.id.in_(mine),
            PhotoShare.claimed_at.is_(None),
            PhotoShare.expires_at > now,
            PublicLink.revoked_at.is_(None),
        )
        .group_by(PhotoShare.id)
        .order_by(PhotoShare.created_at)
    )
    return [
        SentOut(name=member_name(person) if person else None, photos=n, share_id=None)
        for person, n in taken
    ] + [SentOut(name=None, photos=n, share_id=share_id) for share_id, n in waiting]


async def who_can_see(
    db: AsyncSession, entry: Entry, diary: Diary, caller: User, now: datetime
) -> WhoCanSeeOut:
    """The caller may edit the entry."""
    owner = await db.get_one(User, diary.owner_user_id)
    is_owner = caller.id == owner.id
    members = await _members(db, diary, owner)
    outside = await _outside(db, entry, diary, owner, caller)
    invited = await db.scalar(
        select(func.count())
        .select_from(Invitation)
        .where(
            Invitation.diary_id == diary.id,
            Invitation.accepted_at.is_(None),
            Invitation.expires_at > now,
        )
    )
    # Nor can an owner who is deleting their account open it.
    can_open = [owner.deleted_at is None, *(o.can_see_now for o in outside)]
    return WhoCanSeeOut(
        status=entry.status,
        owner=member_out(owner),
        people=len(members) + sum(can_open) if entry.status == PUBLISHED else None,
        members=[InDiaryOut(person=member_out(p), can_edit=edits) for p, edits in members]
        if is_owner
        else None,
        others=sum(p.id != caller.id for p, _ in members),
        invited=(invited or 0) if is_owner else 0,
        outside=outside,
        sent=await _sent(db, entry, owner, caller, now),
    )


class TaggedInOut(BaseModel):
    entry_id: uuid.UUID
    title: str | None
    entry_date: date
    can_see_now: bool  # not while it is a draft, or just for us


class OutsiderOut(BaseModel):
    person: PersonOut
    entries: list[TaggedInOut]  # the newest day first


async def is_inside(db: AsyncSession, diary: Diary, user_id: uuid.UUID) -> bool:
    return (
        await db.scalar(
            select(DiaryPermission.id).where(
                DiaryPermission.diary_id == diary.id, DiaryPermission.user_id == user_id
            )
        )
        is not None
    )


async def from_outside(db: AsyncSession, diary: Diary) -> list[OutsiderOut]:
    """Everybody tagged in the diary who isn't in it, for its owner; by name."""
    rows = await db.execute(
        select(User, Entry.id, Entry.title, Entry.entry_date, Entry.status)
        .join(EntryTag, EntryTag.user_id == User.id)
        .join(Entry, Entry.id == EntryTag.entry_id)
        .where(
            Entry.diary_id == diary.id,
            Entry.deleted_at.is_(None),
            User.id != diary.owner_user_id,
            User.id.not_in(_in_diary(diary)),
            _HERE,
        )
        .order_by(
            func.lower(User.display_name), User.id, Entry.entry_date.desc(), Entry.created_at.desc()
        )
    )
    found: dict[uuid.UUID, OutsiderOut] = {}
    for person, entry_id, title, day, status in rows:
        out = found.setdefault(person.id, OutsiderOut(person=member_out(person), entries=[]))
        out.entries.append(
            TaggedInOut(
                entry_id=entry_id, title=title, entry_date=day, can_see_now=status == PUBLISHED
            )
        )
    return list(found.values())
