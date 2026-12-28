"""Friends (row 147): two people who agreed to pick each other by name.

Being friends opens nothing but the other's name and profile picture. Every read and write of
`friendships` and `friend_links` goes through here. Functions here do not commit. Design:
docs/superpowers/specs/2026-12-28-friends-design.md.
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import ColumnElement, and_, delete, exists, func, literal, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import deletion_state
from app.core.security import decrypt_secret, encrypt_secret, hash_token
from app.models import (
    Diary,
    DiaryPermission,
    FriendLink,
    FriendSend,
    Friendship,
    Invitation,
    TakenBackRecord,
    User,
)
from app.services.profile import has_name, need_a_name
from app.services.public_links import LINK_INACTIVE
from app.services.sharing import lock_diary_sharing, normalize_email
from app.services.taken_back import GONE, pair_id

# Starts the token in the web address, /s/friend-{token}: everything that keeps the /s/ links
# out of logs, search engines and browser telemetry covers it. The API's token includes it.
PREFIX = "friend-"
LINK_TTL = timedelta(days=7)
MAX_FRIENDS = 200
MAX_LINKS = 20  # open at one time


def friends_with(user_id: uuid.UUID) -> ColumnElement[bool]:
    """For a query on User: this person is a friend of *user_id* and not being deleted."""
    pair = or_(
        and_(Friendship.user_a_id == user_id, Friendship.user_b_id == User.id),
        and_(Friendship.user_b_id == user_id, Friendship.user_a_id == User.id),
    )
    return and_(
        User.deleted_at.is_(None),
        User.hard_delete_after.is_(None),
        exists().where(pair).correlate(User),
    )


async def friends_of(db: AsyncSession, user_id: uuid.UUID) -> list[User]:
    """By name, the ones without a name last."""
    name = func.lower(func.nullif(func.trim(User.display_name), ""))
    found = await db.scalars(
        select(User).where(friends_with(user_id)).order_by(name.asc().nulls_last(), User.id)
    )
    return list(found)


async def are_friends(db: AsyncSession, one: uuid.UUID, other: uuid.UUID) -> bool:
    return await db.scalar(select(User.id).where(User.id == other, friends_with(one))) is not None


async def hold_friendship(db: AsyncSession, one: uuid.UUID, other: uuid.UUID) -> bool:
    """`are_friends`, and it stays so until this transaction ends: removing the friend waits,
    and then finds what was shared meanwhile."""
    pair = (Friendship.user_a_id == min(one, other), Friendship.user_b_id == max(one, other))
    held = await db.scalar(
        select(Friendship.id).where(*pair).with_for_update(read=True, key_share=True)
    )
    return held is not None and await are_friends(db, one, other)


async def pick_friend(db: AsyncSession, by: User, friend_id: uuid.UUID) -> User:
    """The friend *by* picked by name, to share something with; `hold_friendship` for why it
    can't end meanwhile."""
    need_a_name(by)
    if not await hold_friendship(db, by.id, friend_id):
        raise HTTPException(status_code=404, detail="not_a_friend")
    friend = await db.get_one(User, friend_id)
    if not has_name(friend):
        raise HTTPException(status_code=409, detail="friend_has_no_name")
    return friend


async def _was_ended(db: AsyncSession, one: uuid.UUID, other: uuid.UUID) -> bool:
    """One of them removed the other, and they haven't agreed again since."""
    a, b = str(min(one, other)), str(max(one, other))
    state = await db.scalar(
        select(TakenBackRecord.state)
        .where(
            TakenBackRecord.subject == "friend",
            TakenBackRecord.subject_id == pair_id(literal(a), literal(b)),
        )
        .order_by(TakenBackRecord.seq.desc())
        .limit(1)
    )
    return state == GONE


async def make_friends(
    db: AsyncSession, one: uuid.UUID, other: uuid.UUID, *, by_itself: bool = False
) -> None:
    """No error when they already are, or for somebody with themself. *by_itself*: neither of
    them just said yes, so somebody who was removed stays removed."""
    if one == other or (by_itself and await _was_ended(db, one, other)):
        return
    await db.execute(
        insert(Friendship)
        .values(id=uuid.uuid4(), user_a_id=min(one, other), user_b_id=max(one, other))
        .on_conflict_do_nothing(constraint="uq_friendships_pair")
    )


async def unfriend(db: AsyncSession, one: uuid.UUID, other: uuid.UUID) -> bool:
    """False when they weren't. `stop_sharing` ends what one shared with the other."""
    gone = await db.scalars(
        delete(Friendship)
        .where(Friendship.user_a_id == min(one, other), Friendship.user_b_id == max(one, other))
        .returning(Friendship.id)
    )
    # What they told each other about goes from both bells, and stays gone if they agree again.
    pair = (one, other)
    await db.execute(
        delete(FriendSend).where(
            FriendSend.from_user_id.in_(pair), FriendSend.to_user_id.in_(pair)
        )
    )
    return gone.first() is not None


async def stop_sharing(db: AsyncSession, owner_id: uuid.UUID, friend_id: uuid.UUID) -> bool:
    """Take *friend_id* out of every diary *owner_id* keeps, those in the trash too: restoring
    one must not bring them back. An invite still waiting for them stops working. False when
    nothing was shared with them."""
    friend = await db.get(User, friend_id)
    if friend is None:
        return False
    owned = select(Diary).where(Diary.owner_user_id == owner_id).order_by(Diary.id)
    diaries = (await db.scalars(owned)).all()
    for diary in diaries:
        await lock_diary_sharing(db, diary)
    # The diary rows before the permission rows, as leaving does (routers/v1/sharing.py), and
    # read again: one handed over meanwhile isn't theirs to change.
    locked = owned.with_for_update(key_share=True).execution_options(populate_existing=True)
    ids = []
    for diary in (await db.scalars(locked)).all():
        ids.append(diary.id)
        if diary.handover_to_user_id == friend_id:
            diary.handover_to_user_id = None
    members = await db.scalars(
        delete(DiaryPermission)
        .where(DiaryPermission.diary_id.in_(ids), DiaryPermission.user_id == friend_id)
        .returning(DiaryPermission.id)
    )
    invites = await db.scalars(
        delete(Invitation)
        .where(
            Invitation.diary_id.in_(ids),
            Invitation.invited_email == normalize_email(friend.email),
            Invitation.accepted_at.is_(None),
        )
        .returning(Invitation.id)
    )
    return bool([*members, *invites])


async def _ensure_room_for_friend(db: AsyncSession, *people: uuid.UUID) -> None:
    for person in people:
        mine = or_(Friendship.user_a_id == person, Friendship.user_b_id == person)
        n = await db.scalar(select(func.count()).select_from(Friendship).where(mine)) or 0
        if n >= MAX_FRIENDS:
            raise HTTPException(status_code=409, detail="too_many_friends")


# --- Links ----------------------------------------------------------------------------------


def _open() -> list[ColumnElement[bool]]:
    return [
        FriendLink.accepted_at.is_(None),
        FriendLink.revoked_at.is_(None),
        FriendLink.expires_at > datetime.now(UTC),
    ]


async def open_links(db: AsyncSession, user_id: uuid.UUID) -> Sequence[FriendLink]:
    found = await db.scalars(
        select(FriendLink)
        .where(FriendLink.user_id == user_id, *_open())
        .order_by(FriendLink.created_at.desc(), FriendLink.id)
    )
    return found.all()


def link_token(link: FriendLink) -> str:
    return decrypt_secret(link.token_encrypted)


async def create_link(db: AsyncSession, user: User) -> FriendLink:
    need_a_name(user)  # whoever opens it sees who it is from
    await _ensure_room_for_friend(db, user.id)
    if len(await open_links(db, user.id)) >= MAX_LINKS:
        raise HTTPException(status_code=409, detail="too_many_friend_links")
    token = PREFIX + secrets.token_urlsafe(32)
    link = FriendLink(
        user_id=user.id,
        token_hash=hash_token(token),
        token_encrypted=encrypt_secret(token),
        expires_at=datetime.now(UTC) + LINK_TTL,
    )
    db.add(link)
    await db.flush()
    return link


async def turn_off_link(db: AsyncSession, user: User, link_id: uuid.UUID) -> None:
    link = await db.scalar(
        select(FriendLink)
        .where(FriendLink.id == link_id, FriendLink.user_id == user.id, *_open())
        .with_for_update()
    )
    if link is None:
        raise HTTPException(status_code=404, detail="not_found")
    link.revoked_at = datetime.now(UTC)


async def resolve_link(
    db: AsyncSession, token: str, *, lock: bool = False
) -> tuple[FriendLink, User]:
    """The link and whose it is; the same 404 for every link that doesn't work."""
    stmt = select(FriendLink).where(FriendLink.token_hash == hash_token(token), *_open())
    link = await db.scalar(stmt.with_for_update() if lock else stmt)
    owner = await db.get(User, link.user_id) if link is not None else None
    if link is None or owner is None or deletion_state(owner) != "active":
        raise HTTPException(status_code=404, detail=LINK_INACTIVE)
    return link, owner


async def accept_link(db: AsyncSession, token: str, user: User) -> User:
    """Make *user* and the link's owner friends. One person per link: its row is locked, and
    whoever comes second finds it used."""
    link, owner = await resolve_link(db, token, lock=True)
    if owner.id == user.id:
        raise HTTPException(status_code=409, detail="own_link")
    if await are_friends(db, owner.id, user.id):
        return owner  # the link is still good for somebody else
    need_a_name(user)
    await _ensure_room_for_friend(db, owner.id, user.id)
    await make_friends(db, owner.id, user.id)
    link.accepted_at = datetime.now(UTC)
    link.accepted_by_user_id = user.id
    await db.flush()
    return owner
