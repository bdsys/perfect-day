"""The bell: what others said about entries a person cares about (row 122), and what the
diary itself has for them (row 128): new drafts to look at, and special days without an
entry (row 140). Also a friend who accepted your link, a diary a friend put you in
(row 147), photos, a wish list or an invitation a friend sent you, an entry somebody tagged
you in, and what an editor of your diary opened or sent to somebody outside it (row 148), or
took off its entries by deleting their own photos (row 156).

Nothing is stored per notice. Every read works the notices out from the comments, reactions
and drafts themselves, the person's access right now and when they last looked, so a deleted
comment, a published draft or a lost membership disappears by itself.

Who hears what: a diary's owner about every comment and reaction on its entries since they own
it; someone who commented (in the diary or tagged in the entry) about later comments on that
entry, but about a reply (row 166) only if it is under their comment or they wrote under that
comment before; a comment's writer about reactions to it; owners and editors about drafts new
to them, one line per diary, about a draft that will share itself and one that did (row 169),
one line for each, and about a special day, one line for all their diaries (a child's
birthday: for that child's diary), never a viewer; nobody about themselves.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Literal, cast

from pydantic import BaseModel
from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    case,
    distinct,
    exists,
    func,
    or_,
    select,
    tuple_,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models import (
    REACTION_KINDS,
    CommentMention,
    CommentReaction,
    Diary,
    DiaryPermission,
    Entry,
    EntryComment,
    EntryPhoto,
    EntryReaction,
    EntrySelfShare,
    EntryTag,
    FriendLink,
    Photo,
    PhotoShare,
    PhotoShareItem,
    User,
)
from app.services.entry_access import finished_for, seen_by_member, tagged_in
from app.services.feed import opened_at
from app.services.friend_sends import parties_for, wish_lists_for
from app.services.friends import friends_with
from app.services.new_drafts import new_drafts
from app.services.photo_shares import sent_by_name
from app.services.profile import member_name
from app.services.public_links import link_token
from app.services.sharing import may_edit_diary
from app.services.special_days import for_bell
from app.services.talk import ReactionKind

WINDOW = timedelta(days=30)
MAX_LINES = 50


class SpecialDayNotice(BaseModel):
    name: str
    childs: bool  # the child's own day, "5 months old", which reads differently
    date: date
    is_today: bool  # in the diary's time zone; the line stays for the days after


class NoticeOut(BaseModel):
    """One line. Never what a comment or a draft says."""

    kind: Literal[
        "comment",
        "also_commented",
        "replied",  # to your comment
        "reply",  # to somebody else's comment on your entry
        "also_replied",  # to a comment you replied to before
        "mentioned",  # you, in a comment
        "reactions",
        "comment_reactions",  # to your comment
        "drafts",
        "special_day",
        "self_share",  # a draft that will share itself
        "self_shared",  # and one that did
        "friend",  # they accepted your link
        "diary_shared",  # they put you in their diary
        "tagged",  # in an entry
        "tagged_friend",  # an editor of your diary tagged somebody who isn't in it
        "photos",  # a friend sent you photos
        "photos_sent",  # an editor of your diary sent its photos to somebody who isn't in it
        "photos_deleted",  # somebody else deleted their photos that were on your entries
        "wish_list",  # a friend sent you its page
        "party",
    ]
    entry_id: uuid.UUID | None  # None: about the diary, not one entry
    entry_title: str | None
    comment_id: uuid.UUID | None = None  # where to look on the entry
    # None: a special day more than one diary has no entry for, or an entry whose diary the
    # person isn't in, being tagged.
    diary_id: uuid.UUID | None
    diary_name: str | None
    drafts: int = 0  # how many are new, for "drafts"
    shares_at: datetime | None = None  # for "self_share"
    people: int = 0  # with how many, for "self_share" and "self_shared"
    photos: int = 0  # how many, for "photos", "photos_sent" and "photos_deleted"
    entries: int = 0  # on how many of the diary's entries they were, for "photos_deleted"
    # For "photos_deleted": they can still edit the diary, so that restoring the photos also
    # brings them back to the entries.
    can_come_back: bool = False
    page_title: str | None = None  # for "wish_list" and "party"
    page_path: str | None = None
    special_day: SpecialDayNotice | None = None  # for "special_day"
    # Newest first, one per person. For "tagged_friend" and "photos_sent":
    # who did it, then for whom.
    names: list[str]
    reactions: list[ReactionKind]
    at: datetime
    is_new: bool


def _readable(user: User) -> list[ColumnElement[bool]]:
    """For a select joined to Entry and Diary: the entry can be opened and talked about."""
    return [
        finished_for(user.id),
        Entry.deleted_at.is_(None),
        Diary.deleted_at.is_(None),
    ]


def _in_the_diary(user: User) -> ColumnElement[bool]:
    return exists().where(DiaryPermission.diary_id == Diary.id, DiaryPermission.user_id == user.id)


def _tags(user: User, since: datetime) -> Select:
    """The entries *user* was tagged in that opened after *since*, and who tagged them."""
    at = opened_at()
    return (
        select(
            at.label("at"),
            User,
            Entry,
            Diary,
            or_(Diary.owner_user_id == user.id, _in_the_diary(user)).label("inside"),
        )
        .join(EntryTag, EntryTag.entry_id == Entry.id)
        .join(Diary, Diary.id == Entry.diary_id)
        .join(User, User.id == EntryTag.tagged_by_user_id)
        .where(
            EntryTag.user_id == user.id,
            tagged_in(user.id),
            Entry.deleted_at.is_(None),
            Diary.deleted_at.is_(None),
            at > since,
        )
    )


def _tags_by_editors(user: User, since: datetime) -> Select:
    """Tags others made in *user*'s own diaries, of people who aren't in them. At once, also in
    a draft: until it opens, the tag can still be taken off before anybody saw anything."""
    tagged = aliased(User)
    inside = exists().where(
        DiaryPermission.diary_id == Diary.id, DiaryPermission.user_id == EntryTag.user_id
    )
    return (
        select(EntryTag.created_at.label("at"), User, tagged, Entry, Diary)
        .join(Entry, Entry.id == EntryTag.entry_id)
        .join(Diary, Diary.id == Entry.diary_id)
        .join(User, User.id == EntryTag.tagged_by_user_id)
        .join(tagged, tagged.id == EntryTag.user_id)
        .where(
            Diary.owner_user_id == user.id,
            seen_by_member(user.id),  # their drafts too
            Entry.deleted_at.is_(None),
            Diary.deleted_at.is_(None),
            EntryTag.tagged_by_user_id != user.id,
            EntryTag.user_id != user.id,
            EntryTag.created_at > since,
            EntryTag.created_at > Diary.owned_since,
            ~inside,
        )
    )


def _can_read(user: User) -> ColumnElement[bool]:
    """For somebody who doesn't own the diary."""
    return or_(_in_the_diary(user), tagged_in(user.id))


def _to_a_comment_of(user: User) -> ColumnElement[bool]:
    above = aliased(EntryComment)
    return exists().where(above.id == EntryComment.reply_to_id, above.user_id == user.id)


def _comments(user: User, since: datetime) -> list[ColumnElement[bool]]:
    """The comments and replies after *since* that *user* hears about."""
    mine = aliased(EntryComment)
    i_wrote_before = [
        mine.user_id == user.id,
        tuple_(mine.created_at, mine.id) < tuple_(EntryComment.created_at, EntryComment.id),
    ]
    i_commented_before = exists().where(mine.entry_id == EntryComment.entry_id, *i_wrote_before)
    i_replied_before = exists().where(
        mine.reply_to_id == EntryComment.reply_to_id, *i_wrote_before
    )
    mine_to_hear = or_(
        and_(EntryComment.reply_to_id.is_(None), i_commented_before),
        _to_a_comment_of(user),
        i_replied_before,
    )
    return [
        *_readable(user),
        EntryComment.created_at > since,
        EntryComment.user_id != user.id,
        # That has its own line, `_mentions` or `_tags`.
        ~exists().where(
            CommentMention.comment_id == EntryComment.id, CommentMention.user_id == user.id
        ),
        or_(
            and_(Diary.owner_user_id == user.id, EntryComment.created_at > Diary.owned_since),
            and_(Diary.owner_user_id != user.id, _can_read(user), mine_to_hear),
        ),
    ]


def _about(
    comment: EntryComment, *, own: bool, to_theirs: bool
) -> Literal["comment", "also_commented", "replied", "reply", "also_replied"]:
    """What a comment is to who hears about it: *own* is their diary, *to_theirs* a reply to
    their comment."""
    if to_theirs:
        return "replied"
    if comment.reply_to_id is None:
        return "comment" if own else "also_commented"
    return "reply" if own else "also_replied"


def _mentions(user: User, since: datetime) -> Select:
    """The comments after *since* that mention *user*. Not one that also tagged them in the
    entry, which has a line already; both were saved at once, so they have the same time."""
    tagged_by_it = exists().where(
        EntryTag.entry_id == Entry.id,
        EntryTag.user_id == user.id,
        EntryTag.created_at == EntryComment.created_at,
    )
    inside = _in_the_diary(user)
    return (
        select(
            EntryComment.created_at.label("at"),
            User,
            Entry,
            Diary,
            inside.label("inside"),
            EntryComment.id.label("comment_id"),
        )
        .join(CommentMention, CommentMention.comment_id == EntryComment.id)
        .join(User, User.id == EntryComment.user_id)
        .join(Entry, Entry.id == EntryComment.entry_id)
        .join(Diary, Diary.id == Entry.diary_id)
        .where(
            *_readable(user),
            CommentMention.user_id == user.id,
            EntryComment.created_at > since,
            EntryComment.user_id != user.id,
            or_(Diary.owner_user_id == user.id, inside, tagged_in(user.id)),
            ~tagged_by_it,
        )
    )


def _reactions(user: User, since: datetime) -> list[ColumnElement[bool]]:
    """The reactions after *since* that *user* hears about: those on their own diaries."""
    return [
        *_readable(user),
        EntryReaction.reacted_at > since,
        EntryReaction.user_id != user.id,
        Diary.owner_user_id == user.id,
        EntryReaction.reacted_at > Diary.owned_since,
    ]


def _comment_reactions(user: User, since: datetime) -> list[ColumnElement[bool]]:
    """The reactions to *user*'s own comments after *since*, where they can still read them."""
    return [
        *_readable(user),
        EntryComment.user_id == user.id,
        CommentReaction.user_id != user.id,
        CommentReaction.reacted_at > since,
        or_(Diary.owner_user_id == user.id, _can_read(user)),
    ]


def _drafts(user: User, since: datetime) -> Select:
    """One row per diary with drafts new to *user*, the newest of them after *since*."""
    stmt = new_drafts(user.id, may_edit_diary(user.id))
    return stmt.having(stmt.selected_columns["at"] > since)


def _self_shares(user: User, since: datetime) -> Select:
    """The drafts that will share themselves, dated when that was first known, and those that
    did, in the diaries *user* may edit. A change moves `shares_at`, not the date."""
    people = (
        select(func.count())
        .where(DiaryPermission.diary_id == Diary.id)
        .correlate(Diary)
        .scalar_subquery()
    )
    clock = EntrySelfShare
    at = case((clock.shares_at.is_not(None), clock.started_at), else_=clock.shared_at)
    return (
        select(
            at.label("at"),
            clock.shares_at,
            func.coalesce(clock.shared_with, people).label("people"),
            Entry,
            Diary,
        )
        .select_from(clock)
        .join(Entry, Entry.id == clock.entry_id)
        .join(Diary, Diary.id == Entry.diary_id)
        .where(
            may_edit_diary(user.id),
            seen_by_member(user.id),  # their drafts
            Entry.deleted_at.is_(None),
            Diary.deleted_at.is_(None),
            or_(
                and_(Entry.status == "draft", clock.shares_at.is_not(None)),
                and_(Entry.status != "draft", clock.shared_at.is_not(None)),
            ),
            at > since,
        )
    )


def _about_a_friend(
    kind: Literal[
        "friend", "diary_shared", "photos", "photos_sent", "photos_deleted", "wish_list", "party"
    ],
    friend: User | None,
    diary: Diary | None,
    at: datetime,
    is_new: bool,
) -> NoticeOut:
    return NoticeOut(
        kind=kind,
        entry_id=None,
        entry_title=None,
        diary_id=diary.id if diary else None,
        diary_name=diary.name if diary else None,
        names=[member_name(friend)],
        reactions=[],
        at=at,
        is_new=is_new,
    )


def _new_friends(user: User, since: datetime) -> Select:
    """Who accepted *user*'s link after *since* and is still a friend."""
    return (
        select(FriendLink.accepted_at.label("at"), User)
        .join(User, User.id == FriendLink.accepted_by_user_id)
        .where(
            FriendLink.user_id == user.id,
            FriendLink.accepted_at > since,
            friends_with(user.id),
        )
    )


def _shared_by_friends(user: User, since: datetime) -> Select:
    """The diaries a friend put *user* in after *since*, and they still are in."""
    return (
        select(DiaryPermission.created_at.label("at"), User, Diary)
        .join(Diary, Diary.id == DiaryPermission.diary_id)
        .join(User, User.id == DiaryPermission.added_by_user_id)
        .where(
            DiaryPermission.user_id == user.id,
            DiaryPermission.created_at > since,
            Diary.deleted_at.is_(None),
        )
    )


def _sent_photos(since: datetime) -> Select:
    """The photos sent to friends by name after *since*, one row per time."""
    count = (
        select(func.count())
        .where(PhotoShareItem.share_id == PhotoShare.id)
        .correlate(PhotoShare)
        .scalar_subquery()
    )
    return (
        select(PhotoShare.claimed_at.label("at"), count.label("photos"))
        .select_from(PhotoShare)
        .where(PhotoShare.claimed_at > since, sent_by_name())
    )


def _photos_for(user: User, since: datetime) -> Select:
    return (
        _sent_photos(since)
        .add_columns(User)
        .join(User, User.id == PhotoShare.created_by_user_id)
        .where(PhotoShare.claimed_by_user_id == user.id)
    )


def _photos_by_editors(user: User, since: datetime) -> Select:
    """Out of *user*'s own diaries, by others, to people who aren't in them. The photos can't be
    taken back, so the line stays when the entry or either person is gone since."""
    by, to = aliased(User), aliased(User)
    inside = exists().where(
        DiaryPermission.diary_id == PhotoShare.diary_id,
        DiaryPermission.user_id == PhotoShare.claimed_by_user_id,
    )
    return (
        _sent_photos(since)
        .add_columns(by, to, Entry, Diary)
        .join(Diary, Diary.id == PhotoShare.diary_id)
        .outerjoin(by, by.id == PhotoShare.created_by_user_id)
        .outerjoin(to, to.id == PhotoShare.claimed_by_user_id)
        .outerjoin(
            Entry,
            and_(
                Entry.id == PhotoShare.entry_id,
                Entry.deleted_at.is_(None),
                seen_by_member(user.id),
            ),
        )
        .where(
            Diary.owner_user_id == user.id,
            Diary.deleted_at.is_(None),
            PhotoShare.claimed_at > Diary.owned_since,
            PhotoShare.created_by_user_id.is_distinct_from(user.id),
            PhotoShare.claimed_by_user_id.is_distinct_from(user.id),
            ~inside,
        )
    )


def _photos_deleted_by_others(user: User, since: datetime) -> Select:
    """Their own photos that were on entries of *user*'s diaries, one row per person, diary and
    day (UTC): several goes are one line, dated by the last. Restored, or taken off the entry,
    a photo isn't counted any more. An entry that was in the trash meanwhile shows its line once
    it is restored, dated when the photos were deleted."""
    return (
        select(
            func.max(Photo.deleted_at).label("at"),
            func.count(distinct(Photo.id)).label("photos"),
            func.array_agg(distinct(Entry.id)).label("entry_ids"),
            may_edit_diary(User.id).label("can_come_back"),
            User,
            Diary,
        )
        .select_from(Photo)
        .join(EntryPhoto, EntryPhoto.photo_id == Photo.id)
        .join(Entry, Entry.id == EntryPhoto.entry_id)
        .join(Diary, Diary.id == Entry.diary_id)
        .join(User, User.id == Photo.user_id)
        .where(
            Diary.owner_user_id == user.id,
            seen_by_member(user.id),  # their drafts too
            Entry.deleted_at.is_(None),
            Diary.deleted_at.is_(None),
            Photo.user_id != user.id,
            Photo.deleted_at > since,
            Photo.deleted_at > Diary.owned_since,
        )
        .group_by(func.date_trunc("day", Photo.deleted_at, "UTC"), User.id, Diary.id)
    )


async def notices(
    db: AsyncSession, user: User, now: datetime, days_now: datetime
) -> list[NoticeOut]:
    """The person's notices, newest first. Reactions to one entry are one line, and so are
    the new drafts of one diary. *days_now*: the time for special days
    (special_days.special_days_now)."""
    since = now - WINDOW
    seen = user.bell_seen_at

    def is_new(at: datetime) -> bool:
        return seen is None or at > seen

    lines: list[NoticeOut] = []
    for at, friend in (await db.execute(_new_friends(user, since))).all():
        lines.append(_about_a_friend("friend", friend, None, at, is_new(at)))
    for at, friend, diary in (await db.execute(_shared_by_friends(user, since))).all():
        lines.append(_about_a_friend("diary_shared", friend, diary, at, is_new(at)))
    for at, by, entry, diary, inside in (await db.execute(_tags(user, since))).all():
        lines.append(
            NoticeOut(
                kind="tagged",
                entry_id=entry.id,
                entry_title=entry.title,
                diary_id=diary.id if inside else None,
                diary_name=diary.name if inside else None,
                names=[member_name(by)],
                reactions=[],
                at=at,
                is_new=is_new(at),
            )
        )
    for at, by, tagged, entry, diary in (await db.execute(_tags_by_editors(user, since))).all():
        lines.append(
            NoticeOut(
                kind="tagged_friend",
                entry_id=entry.id,
                entry_title=entry.title,
                diary_id=diary.id,
                diary_name=diary.name,
                names=[member_name(by), member_name(tagged)],
                reactions=[],
                at=at,
                is_new=is_new(at),
            )
        )
    for at, photos, sender in (await db.execute(_photos_for(user, since))).all():
        told = _about_a_friend("photos", sender, None, at, is_new(at))
        told.photos = photos
        lines.append(told)
    for at, photos, by, to, entry, diary in (
        await db.execute(_photos_by_editors(user, since))
    ).all():
        told = _about_a_friend("photos_sent", by, diary, at, is_new(at))
        told.names.append(member_name(to))
        told.photos = photos
        if entry is not None:
            told.entry_id, told.entry_title = entry.id, entry.title
        lines.append(told)
    gone = (await db.execute(_photos_deleted_by_others(user, since))).all()
    named = await db.execute(
        select(Entry.id, Entry.title).where(
            Entry.id.in_([row.entry_ids[0] for row in gone if len(row.entry_ids) == 1])
        )
    )
    titles = {row.id: row.title for row in named}
    for at, photos, entry_ids, can_come_back, by, diary in gone:
        told = _about_a_friend("photos_deleted", by, diary, at, is_new(at))
        told.photos, told.entries = photos, len(entry_ids)
        told.can_come_back = can_come_back
        if len(entry_ids) == 1:
            told.entry_id, told.entry_title = entry_ids[0], titles.get(entry_ids[0])
        lines.append(told)
    for pages in (wish_lists_for, parties_for):
        for at, sender, title, link, kind in (await db.execute(pages(user, since))).all():
            told = _about_a_friend(kind, sender, None, at, is_new(at))
            told.page_title, told.page_path = title, f"/p/{link_token(link)}"
            lines.append(told)
    if user.notify_comments:
        mentioned = await db.execute(_mentions(user, since))
        for at, author, entry, diary, member, comment_id in mentioned.all():
            shown = member or diary.owner_user_id == user.id
            lines.append(
                NoticeOut(
                    kind="mentioned",
                    entry_id=entry.id,
                    entry_title=entry.title,
                    comment_id=comment_id,
                    diary_id=diary.id if shown else None,
                    diary_name=diary.name if shown else None,
                    names=[member_name(author)],
                    reactions=[],
                    at=at,
                    is_new=is_new(at),
                )
            )
        rows = await db.execute(
            select(EntryComment, User, Entry, Diary, _in_the_diary(user), _to_a_comment_of(user))
            .join(User, User.id == EntryComment.user_id)
            .join(Entry, Entry.id == EntryComment.entry_id)
            .join(Diary, Diary.id == Entry.diary_id)
            .where(*_comments(user, since))
            .order_by(EntryComment.created_at.desc(), EntryComment.id.desc())
            .limit(MAX_LINES)
        )
        for comment, author, entry, diary, member, to_theirs in rows.all():
            at, own = comment.created_at, diary.owner_user_id == user.id
            lines.append(
                NoticeOut(
                    kind=_about(comment, own=own, to_theirs=to_theirs),
                    entry_id=entry.id,
                    entry_title=entry.title,
                    comment_id=comment.id,
                    diary_id=diary.id if own or member else None,
                    diary_name=diary.name if own or member else None,
                    names=[member_name(author)],
                    reactions=[],
                    at=at,
                    is_new=is_new(at),
                )
            )
    if user.notify_reactions:
        rows = await db.execute(
            select(EntryReaction, User, Entry, Diary)
            .join(User, User.id == EntryReaction.user_id)
            .join(Entry, Entry.id == EntryReaction.entry_id)
            .join(Diary, Diary.id == Entry.diary_id)
            .where(*_reactions(user, since))
            .order_by(EntryReaction.reacted_at.desc(), EntryReaction.user_id)
        )
        on_comments = await db.execute(
            select(CommentReaction, User, Entry, Diary, _in_the_diary(user))
            .join(User, User.id == CommentReaction.user_id)
            .join(EntryComment, EntryComment.id == CommentReaction.comment_id)
            .join(Entry, Entry.id == EntryComment.entry_id)
            .join(Diary, Diary.id == Entry.diary_id)
            .where(*_comment_reactions(user, since))
            .order_by(CommentReaction.reacted_at.desc(), CommentReaction.user_id)
        )
        # One line for an entry, and one for a comment.
        by_thing: dict[uuid.UUID, NoticeOut] = {}
        reacted = [(r, p, e, d, True, None) for r, p, e, d in rows.all()]
        reacted += [
            (r, p, e, d, member or d.owner_user_id == user.id, r.comment_id)
            for r, p, e, d, member in on_comments.all()
        ]
        for reaction, person, entry, diary, shown, comment_id in reacted:
            thing = comment_id or entry.id
            line = by_thing.get(thing)
            if line is None:  # the newest comes first and dates the line
                line = by_thing[thing] = NoticeOut(
                    kind="comment_reactions" if comment_id else "reactions",
                    entry_id=entry.id,
                    entry_title=entry.title,
                    comment_id=comment_id,
                    diary_id=diary.id if shown else None,
                    diary_name=diary.name if shown else None,
                    names=[],
                    reactions=[],
                    at=reaction.reacted_at,
                    is_new=is_new(reaction.reacted_at),
                )
            line.names.append(member_name(person))
            if reaction.kind not in line.reactions:
                line.reactions.append(cast(ReactionKind, reaction.kind))
        for line in by_thing.values():
            line.reactions.sort(key=REACTION_KINDS.index)
        lines.extend(by_thing.values())
    if user.notify_diary:
        for row in (await db.execute(_drafts(user, since))).all():
            lines.append(
                NoticeOut(
                    kind="drafts",
                    entry_id=None,
                    entry_title=None,
                    diary_id=row.diary_id,
                    diary_name=row.diary_name,
                    drafts=row.drafts,
                    names=[],
                    reactions=[],
                    at=row.at,
                    is_new=is_new(row.at),
                )
            )
        for at, shares_at, people, entry, diary in (
            await db.execute(_self_shares(user, since))
        ).all():
            lines.append(
                NoticeOut(
                    kind="self_share" if shares_at else "self_shared",
                    entry_id=entry.id,
                    entry_title=entry.title,
                    diary_id=diary.id,
                    diary_name=diary.name,
                    shares_at=shares_at,
                    people=people,
                    names=[],
                    reactions=[],
                    at=at,
                    is_new=is_new(at),
                )
            )
        for special in await for_bell(db, user.id, days_now):
            only = special.diaries[0] if len(special.diaries) == 1 else None
            lines.append(
                NoticeOut(
                    kind="special_day",
                    entry_id=None,
                    entry_title=None,
                    diary_id=only.id if only else None,
                    diary_name=only.name if only else None,
                    special_day=SpecialDayNotice(
                        name=special.occasion.title,
                        childs=special.occasion.diary_id is not None,
                        date=special.occasion.on,
                        is_today=special.is_today,
                    ),
                    names=[],
                    reactions=[],
                    at=special.since,
                    is_new=is_new(special.since),
                )
            )
    return sorted(lines, key=lambda n: n.at, reverse=True)[:MAX_LINES]


async def new_notices(db: AsyncSession, user: User, now: datetime, days_now: datetime) -> int:
    """How many of the person's notices are new: the number on the bell."""
    since = now - WINDOW
    if user.bell_seen_at is not None:
        since = max(since, user.bell_seen_at)
    total = 0
    always = (
        _new_friends,
        _shared_by_friends,
        _tags,
        _tags_by_editors,
        _photos_for,
        _photos_by_editors,
        _photos_deleted_by_others,
        wish_lists_for,
        parties_for,
    )
    for stmt in (about(user, since) for about in always):
        only_at = stmt.with_only_columns(stmt.selected_columns["at"])
        total += await db.scalar(select(func.count()).select_from(only_at.subquery())) or 0
    if user.notify_comments:
        stmt = (
            select(func.count())
            .select_from(EntryComment)
            .join(Entry, Entry.id == EntryComment.entry_id)
            .join(Diary, Diary.id == Entry.diary_id)
            .where(*_comments(user, since))
        )
        total += await db.scalar(stmt) or 0
        stmt = select(func.count()).select_from(_mentions(user, since).subquery())
        total += await db.scalar(stmt) or 0
    if user.notify_reactions:
        stmt = (
            select(func.count(distinct(EntryReaction.entry_id)))
            .join(Entry, Entry.id == EntryReaction.entry_id)
            .join(Diary, Diary.id == Entry.diary_id)
            .where(*_reactions(user, since))
        )
        total += await db.scalar(stmt) or 0
        stmt = (
            select(func.count(distinct(CommentReaction.comment_id)))
            .join(EntryComment, EntryComment.id == CommentReaction.comment_id)
            .join(Entry, Entry.id == EntryComment.entry_id)
            .join(Diary, Diary.id == Entry.diary_id)
            .where(*_comment_reactions(user, since))
        )
        total += await db.scalar(stmt) or 0
    if user.notify_diary:
        stmt = select(func.count()).select_from(_drafts(user, since).subquery())
        total += await db.scalar(stmt) or 0
        mine = _self_shares(user, since)
        only_at = mine.with_only_columns(mine.selected_columns["at"])
        total += await db.scalar(select(func.count()).select_from(only_at.subquery())) or 0
        total += sum(day.since > since for day in await for_bell(db, user.id, days_now))
    return total


async def mark_bell_seen(db: AsyncSession, user: User, *, up_to: datetime) -> None:
    """The person saw the bell as it was at *up_to*. Never moves the time back."""
    await db.execute(
        update(User)
        .where(User.id == user.id, or_(User.bell_seen_at.is_(None), User.bell_seen_at < up_to))
        .values(bell_seen_at=up_to)
        .execution_options(synchronize_session=False)
    )
    await db.commit()
