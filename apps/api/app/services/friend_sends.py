"""A wish list or an invitation sent to a friend by name (row 147, release 2).

It gives no access: the page has a link, and the friend's bell offers it. The link is looked up
each time the bell is read, so a page that is unpublished, turned off or past its week is not
offered, and a new link replaces the old one. The only reader and writer of `friend_sends`.
Functions here do not commit.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import Date, Select, cast, func, literal, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models import Diary, FriendSend, Party, PublicLink, User, WishList
from app.services.friends import friends_with, pick_friend
from app.services.profile import PersonOut, member_out
from app.services.public_links import LINK_GRACE_DAYS, active_link, link_expired


async def send_page(
    db: AsyncSession, page: WishList | Party, diary: Diary, by: User, friend_id: uuid.UUID
) -> None:
    """Tell a friend about a published page. No error when they were told already."""
    is_list = isinstance(page, WishList)
    day = page.list_date if isinstance(page, WishList) else page.party_date
    link = await active_link(db, kind="wish_list" if is_list else "party", target_id=page.id)
    if page.status != "published" or link is None or link_expired(day, diary.timezone):
        raise HTTPException(status_code=409, detail="page_closed")
    friend = await pick_friend(db, by, friend_id)
    target = {"wish_list_id": page.id} if is_list else {"party_id": page.id}
    await db.execute(
        insert(FriendSend)
        .values(id=uuid.uuid4(), from_user_id=by.id, to_user_id=friend.id, **target)
        .on_conflict_do_nothing()
    )


async def sent_to(db: AsyncSession, page: WishList | Party) -> list[PersonOut]:
    """Who was told about it, for those who manage it."""
    column = FriendSend.wish_list_id if isinstance(page, WishList) else FriendSend.party_id
    people = await db.scalars(
        select(User)
        .join(FriendSend, FriendSend.to_user_id == User.id)
        .where(column == page.id, User.deleted_at.is_(None))
        .order_by(FriendSend.created_at, FriendSend.id)
    )
    return [member_out(p) for p in people]


def _open_pages(
    user: User, since: datetime, page: type[WishList] | type[Party], kind: str
) -> Select:
    column = FriendSend.wish_list_id if page is WishList else FriendSend.party_id
    day = WishList.list_date if page is WishList else Party.party_date
    owner = aliased(User)
    today = cast(func.timezone(Diary.timezone, func.now()), Date)
    return (
        select(
            FriendSend.created_at.label("at"),
            User,
            page.title.label("title"),
            PublicLink,
            literal(kind).label("kind"),
        )
        .join(User, User.id == FriendSend.from_user_id)
        .join(page, page.id == column)
        .join(Diary, Diary.id == page.diary_id)
        .join(owner, owner.id == Diary.owner_user_id)
        .join(PublicLink, (PublicLink.target_id == page.id) & (PublicLink.kind == kind))
        .where(
            FriendSend.to_user_id == user.id,
            FriendSend.created_at > since,
            friends_with(user.id),
            page.status == "published",
            Diary.deleted_at.is_(None),
            owner.deleted_at.is_(None),
            owner.hard_delete_after.is_(None),
            PublicLink.revoked_at.is_(None),
            today <= day + LINK_GRACE_DAYS,  # as public_links.link_expired
        )
    )


def wish_lists_for(user: User, since: datetime) -> Select:
    """The wish lists friends sent *user* after *since* that still open, for the bell."""
    return _open_pages(user, since, WishList, "wish_list")


def parties_for(user: User, since: datetime) -> Select:
    """The same for invitations."""
    return _open_pages(user, since, Party, "party")
