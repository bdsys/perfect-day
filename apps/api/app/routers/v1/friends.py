"""Friends (row 147): your list, the links you made, and opening somebody else's.

A token, and who a friend is, are only ever in a request or response body: addresses end up in
logs.
"""

from __future__ import annotations

import base64
import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.core.text import InputModel
from app.models import Diary, DiaryPermission, FriendLink, User
from app.routers.v1.profile import _jpeg
from app.services import friends
from app.services.friend_sends import pages_from, renew_links
from app.services.profile import PersonOut, has_name, member_out
from app.services.tags import count_tags_from, end_tags_from

router = APIRouter(tags=["friends"])


class SharedDiaryOut(BaseModel):
    id: uuid.UUID
    name: str
    yours: bool  # False: it is theirs, and you are in it


class FriendOut(PersonOut):
    has_name: bool  # False: `name` is "Someone", and nobody can pick them by it
    diaries: list[SharedDiaryOut]
    tagged_entries: int  # how many close when the caller removes them (row 148)
    sent_pages: list[str]  # wish lists and invitations by name: they stay open by their link


class FriendLinkOut(BaseModel):
    id: uuid.UUID
    token: str
    expires_at: datetime


class FriendsOut(BaseModel):
    friends: list[FriendOut]
    links: list[FriendLinkOut]  # still waiting, newest first


class FriendIn(BaseModel):
    user_id: uuid.UUID


class RemoveIn(FriendIn):
    # Theirs to the caller's diaries, and to the entries they are tagged in. Without it, removing
    # a friend ends that (Andrew, 2026-12-28).
    keep_access: bool = False
    # For the pages the caller sent them by name: only when asked, because everybody else with
    # the old link needs the new one (Andrew, 2026-12-28).
    new_links: bool = False


class TokenIn(InputModel):
    token: str = Field(min_length=1, max_length=200)


class AcceptedOut(BaseModel):
    person: PersonOut


class LookOut(AcceptedOut):
    state: Literal["open", "own", "friends"]
    # The profile picture, as a data: address. /people/{id}/avatar is for friends, and this
    # person isn't one yet.
    picture: str | None


def _link_out(link: FriendLink) -> FriendLinkOut:
    return FriendLinkOut(id=link.id, token=friends.link_token(link), expires_at=link.expires_at)


@router.get("/friends", response_model=FriendsOut)
async def list_friends(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> FriendsOut:
    people = await friends.friends_of(db, user.id)
    ids = [p.id for p in people]
    shared: dict[uuid.UUID, list[SharedDiaryOut]] = {i: [] for i in ids}
    rows = await db.execute(
        select(Diary, DiaryPermission.user_id)
        .join(DiaryPermission, DiaryPermission.diary_id == Diary.id)
        .where(
            Diary.deleted_at.is_(None),
            or_(
                and_(Diary.owner_user_id == user.id, DiaryPermission.user_id.in_(ids)),
                and_(Diary.owner_user_id.in_(ids), DiaryPermission.user_id == user.id),
            ),
        )
        .order_by(Diary.name, Diary.id)
    )
    for diary, member_id in rows:
        yours = diary.owner_user_id == user.id
        shared[member_id if yours else diary.owner_user_id].append(
            SharedDiaryOut(id=diary.id, name=diary.name, yours=yours)
        )
    tagged = await count_tags_from(db, user.id)
    sent = await pages_from(db, user.id)
    return FriendsOut(
        friends=[
            FriendOut(
                **member_out(p).model_dump(),
                has_name=has_name(p),
                diaries=shared[p.id],
                tagged_entries=tagged.get(p.id, 0),
                sent_pages=sent.get(p.id, []),
            )
            for p in people
        ],
        links=[_link_out(link) for link in await friends.open_links(db, user.id)],
    )


@router.post("/friends/remove", status_code=status.HTTP_204_NO_CONTENT)
async def remove_friend(
    body: RemoveIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    if body.new_links and not await renew_links(db, user.id, body.user_id):
        # They removed the caller first, or the pages closed: never a tick that did nothing.
        raise HTTPException(status_code=409, detail="sent_pages_changed")
    ended = await friends.unfriend(db, user.id, body.user_id)
    # Also when they removed the caller first: the page said they would lose the diaries.
    if not body.keep_access:
        ended = await friends.stop_sharing(db, user.id, body.user_id) or ended
        ended = await end_tags_from(db, user.id, body.user_id) or ended
    if not ended:
        raise HTTPException(status_code=404, detail="not_found")


@router.post("/friend-links", response_model=FriendLinkOut, status_code=status.HTTP_201_CREATED)
async def make_link(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> FriendLinkOut:
    return _link_out(await friends.create_link(db, user))


@router.delete("/friend-links/{link_id}", status_code=status.HTTP_204_NO_CONTENT)
async def turn_off_link(
    link_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> None:
    await friends.turn_off_link(db, user, link_id)


@router.post("/friend-links/look", response_model=LookOut)
async def look_at_link(
    body: TokenIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> LookOut:
    """Who it is from. Changes nothing."""
    _, owner = await friends.resolve_link(db, body.token)
    state: Literal["open", "own", "friends"] = "open"
    if owner.id == user.id:
        state = "own"
    elif await friends.are_friends(db, user.id, owner.id):
        state = "friends"
    picture = None
    if owner.avatar_s3_key is not None and owner.avatar_dek_ciphertext is not None:
        jpeg = await _jpeg(owner, owner.avatar_s3_key, owner.avatar_dek_ciphertext)
        if jpeg is not None:
            picture = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()
    return LookOut(person=member_out(owner), state=state, picture=picture)


@router.post("/friend-links/accept", response_model=AcceptedOut)
async def accept_link(
    body: TokenIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> AcceptedOut:
    return AcceptedOut(person=member_out(await friends.accept_link(db, body.token, user)))
