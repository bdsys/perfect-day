"""A wish list or an invitation sent to a friend by name (row 147, release 2).

It gives no access: the page has a link, and the friend's bell offers it. The link is looked up
each time the bell is read, so a page that is unpublished, turned off or past its week is not
offered, and a new link replaces the old one. The only reader and writer of `friend_sends`.
Functions here do not commit.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import Date, Select, cast, func, literal, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models import Diary, FriendSend, Party, PublicLink, User, WishList
from app.services.friends import friends_with, pick_friend
from app.services.profile import PersonOut, member_out
from app.services.public_links import (
    LINK_GRACE_DAYS,
    LinkKind,
    active_link,
    create_link,
    link_expired,
)
from app.services.sharing import may_edit_diary

_PAGES: tuple[tuple[type[WishList] | type[Party], LinkKind], ...] = (
    (WishList, "wish_list"),
    (Party, "party"),
)


async def send_page(
    db: AsyncSession, page: WishList | Party, diary: Diary, by: User, friend_id: uuid.UUID
) -> None:
    """Tell a friend about a published page. No error when their bell still says so."""
    is_list = isinstance(page, WishList)
    day = page.list_date if isinstance(page, WishList) else page.party_date
    link = await active_link(db, kind="wish_list" if is_list else "party", target_id=page.id)
    if page.status != "published" or link is None or link_expired(day, diary.timezone):
        raise HTTPException(status_code=409, detail="page_closed")
    friend = await pick_friend(db, by, friend_id)
    if any(p.id == friend.id for p in await sent_to(db, page)):
        return
    target = "wish_list_id" if is_list else "party_id"
    row = {"from_user_id": by.id, "created_at": func.now()}
    await db.execute(
        insert(FriendSend)
        .values(id=uuid.uuid4(), to_user_id=friend.id, **{target: page.id}, **row)
        .on_conflict_do_update(index_elements=["to_user_id", target], set_=row)
    )


async def sent_to(db: AsyncSession, page: WishList | Party) -> list[PersonOut]:
    """Who has it in their bell, for those who manage it. Not somebody whose line is gone, by
    its age or because its sender left the diary: they can be told again."""
    from app.services.bell import WINDOW

    column = FriendSend.wish_list_id if isinstance(page, WishList) else FriendSend.party_id
    people = await db.scalars(
        select(User)
        .join(FriendSend, FriendSend.to_user_id == User.id)
        .join(Diary, Diary.id == page.diary_id)
        .where(
            column == page.id,
            User.deleted_at.is_(None),
            FriendSend.created_at > func.now() - WINDOW,
            may_edit_diary(FriendSend.from_user_id),
        )
        .order_by(FriendSend.created_at, FriendSend.id)
    )
    return [member_out(p) for p in people]


def _open_pages(page: type[WishList] | type[Party], kind: LinkKind) -> Select:
    """The pages people were told about that open now, by somebody who may still send them."""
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
        .select_from(FriendSend)
        .join(User, User.id == FriendSend.from_user_id)
        .join(page, page.id == column)
        .join(Diary, Diary.id == page.diary_id)
        .join(owner, owner.id == Diary.owner_user_id)
        .join(PublicLink, (PublicLink.target_id == page.id) & (PublicLink.kind == kind))
        .where(
            may_edit_diary(FriendSend.from_user_id),
            page.status == "published",
            Diary.deleted_at.is_(None),
            owner.deleted_at.is_(None),
            owner.hard_delete_after.is_(None),
            PublicLink.revoked_at.is_(None),
            today <= day + LINK_GRACE_DAYS,  # as public_links.link_expired
        )
    )


def _for_bell(stmt: Select, user: User, since: datetime) -> Select:
    return stmt.where(
        FriendSend.to_user_id == user.id, FriendSend.created_at > since, friends_with(user.id)
    )


def wish_lists_for(user: User, since: datetime) -> Select:
    """The wish lists friends sent *user* after *since* that still open, for the bell."""
    return _for_bell(_open_pages(WishList, "wish_list"), user, since)


def parties_for(user: User, since: datetime) -> Select:
    """The same for invitations."""
    return _for_bell(_open_pages(Party, "party"), user, since)


async def pages_from(db: AsyncSession, user_id: uuid.UUID) -> dict[uuid.UUID, list[str]]:
    """The titles of the pages that open now, by whom *user_id* sent them to. They stay open to
    anyone with the link, also after a friend is removed."""
    found: dict[uuid.UUID, list[str]] = defaultdict(list)
    for page, kind in _PAGES:
        rows = await db.execute(
            _open_pages(page, kind)
            .with_only_columns(FriendSend.to_user_id, page.title)
            .where(FriendSend.from_user_id == user_id)
            .order_by(FriendSend.created_at, FriendSend.id)
        )
        for to, title in rows:
            found[to].append(title)
    return found


async def renew_links(db: AsyncSession, user_id: uuid.UUID, friend_id: uuid.UUID) -> int:
    """A new link for each open page *user_id* sent this friend, so the one they have stops
    working. Before the friendship ends, which takes the sends with it; sending holds the page
    before the friendship too. How many there were."""
    renewed = 0
    for page, kind in _PAGES:
        sent = (
            _open_pages(page, kind)
            .with_only_columns(page.id)
            .where(FriendSend.from_user_id == user_id, FriendSend.to_user_id == friend_id)
        )
        held = select(page).where(page.id.in_(sent)).order_by(page.id).with_for_update()
        found: Sequence[WishList | Party] = (await db.scalars(held)).all()
        for one in found:
            await create_link(db, diary_id=one.diary_id, kind=kind, target_id=one.id)
            renewed += 1
    return renewed
