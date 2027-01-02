"""What is in "Download my data", and nothing else (row 159; Andrew, 2026-12-30: A).

- Everything in the diaries they own, drafts and "Just for us" entries as they chose.
- From diaries shared with them only their own photos, and their own comments on entries they
  can open now: a comment on any other entry would tell that it is still there.
- Of somebody else's photo never when or where it was taken. Never anybody's email address but
  their own, the guests of a calendar event, or what a party guest wrote about food.

Each model names what it lets out. `coverage.py` lists what stays behind, and why.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, tzinfo
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import ColumnElement, and_, exists, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.arrays import among
from app.models import (
    AgreementAcceptance,
    AutoCreationRule,
    CommentMention,
    CommentReaction,
    DeveloperMessage,
    Diary,
    DiaryPermission,
    Entry,
    EntryComment,
    EntryPhoto,
    EntryReaction,
    Party,
    PartyQuestion,
    PartyRsvp,
    Photo,
    SpecialDayChoice,
    User,
    WishList,
    WishListItem,
)
from app.services.entry_access import PUBLISHED
from app.services.export.choices import Choices
from app.services.friends import friends_of
from app.services.photo_ingest import photo_zone
from app.services.photo_library import _in_diary, _known_to, in_library
from app.services.photo_order import photos_in_order
from app.services.profile import member_name
from app.services.viewer_entry import ViewerWeather
from app.services.zip_stream import ENDING

GIF_PAGE = "https://klipy.com/gifs/"


class SpecialDayX(BaseModel):
    day: str
    diary_id: uuid.UUID | None  # None: a holiday
    on: bool | None  # None: as Perfect Day has it
    skipped_on: date | None


class AgreedX(BaseModel):
    terms: str | None
    change: int | None
    at: datetime


class MessageX(BaseModel):
    text: str
    sent_at: datetime


class AccountX(BaseModel):
    name: str | None
    email: str
    email_confirmed_at: datetime | None
    plan: str
    since: datetime
    temperature_unit: str
    theme: str
    icon: str | None
    notices_for_comments: bool
    notices_for_reactions: bool
    notices_from_the_diary: bool
    weekly_round_up: bool
    email_before_an_entry_shares_itself: bool
    gifs_by_themselves: bool
    friends: list[str]
    special_days: list[SpecialDayX]
    agreed_to: list[AgreedX]
    messages_to_us: list[MessageX]


class PersonX(BaseModel):
    name: str
    role: str


class RuleX(BaseModel):
    name: str
    on: bool
    made_by: str
    condition: dict[str, Any]
    options: dict[str, Any]
    created_at: datetime


class EventX(BaseModel):
    title: str
    starts_at: datetime | None
    ends_at: datetime | None
    place: str
    notes: str
    source: str


class ReactionX(BaseModel):
    by: str
    kind: str
    at: datetime


class CommentReactionX(ReactionX):
    """To a comment or a reply."""


class CommentX(BaseModel):
    id: uuid.UUID
    reply_to: uuid.UUID | None  # the comment it stands under
    by: str
    at: datetime
    text: str
    gif: str | None
    mentions: list[str]
    reactions: list[CommentReactionX]


class EntryX(BaseModel):
    id: uuid.UUID
    day: date
    last_day: date | None
    title: str | None
    text: str | None
    status: Literal["draft", "published", "just_us"]
    made_by: str  # a name, or "Perfect Day"
    created_at: datetime
    updated_at: datetime
    published_at: datetime | None
    time_zone: str | None  # None: the diary's
    place: str | None
    place_from: Literal["parent", "photo", "event", "home"] | None
    place_far: bool  # the nearest town we know, over 25 km from the photo
    lat: float | None
    lon: float | None
    weather: list[ViewerWeather]  # one for each day
    tagged: list[str]
    photo_ids: list[uuid.UUID]
    events: list[EventX]
    comments: list[CommentX]
    reactions: list[ReactionX]


class GiftX(BaseModel):
    name: str
    link: str | None
    note: str | None
    several_can_give_it: bool
    claimed_by: list[str]


class WishListX(BaseModel):
    id: uuid.UUID
    title: str
    day: date
    list_link: str | None
    status: str
    published_at: datetime | None
    gifts: list[GiftX]


class PollAnswerX(BaseModel):
    question: str
    answer: str


class AnswerX(BaseModel):
    name: str
    answer: str
    adults: int
    children: int
    poll: list[PollAnswerX]


class InvitationX(BaseModel):
    id: uuid.UUID
    title: str
    day: date
    starts: time
    ends: time | None
    place: str | None
    address: str | None
    note: str | None
    answer_by: date | None
    wish_list_id: uuid.UUID | None
    no_gifts: bool
    status: str
    published_at: datetime | None
    cancelled_at: datetime | None
    answers: list[AnswerX]


class DiaryX(BaseModel):
    id: uuid.UUID
    name: str
    about: str | None
    relation: str
    birth_date: date | None
    voice: str | None
    tone: str
    time_zone: str
    home: str | None
    home_lat: float | None
    home_lon: float | None
    reads_the_calendar: bool
    reads_it_every_minutes: int
    cover_photo_id: uuid.UUID | None
    created_at: datetime
    people: list[PersonX]
    rules: list[RuleX]
    entries: list[EntryX]
    wish_lists: list[WishListX]
    invitations: list[InvitationX]


class PhotoX(BaseModel):
    id: uuid.UUID
    file: str  # its name in the zips
    yours: bool
    type: str
    bytes: int | None  # noqa: A003
    # Theirs only. Of somebody else's photo we never say when or where.
    taken_at: datetime | None
    camera_said: datetime | None  # when they changed the date
    lat: float | None
    lon: float | None
    added_at: datetime | None


class OwnCommentX(BaseModel):
    entry_date: date
    diary: str | None  # None: only tagged in it, and never told the diary's name
    at: datetime
    text: str
    gif: str | None


class Export(BaseModel):
    version: Literal[1] = 1
    made_at: datetime
    time_zone: str  # of the times in the photos' file names
    account: AccountX | None
    diaries: list[DiaryX]
    photos: list[PhotoX]
    comments_elsewhere: list[OwnCommentX]  # in diaries shared with them


def owned(user_id: uuid.UUID) -> ColumnElement[bool]:
    """For a query with Diary."""
    return and_(Diary.owner_user_id == user_id, Diary.deleted_at.is_(None))


def entries_in(drafts: bool) -> ColumnElement[bool]:
    """For a query with Entry, within diaries the person owns: they may see every one."""
    return and_(Entry.deleted_at.is_(None), true() if drafts else Entry.status == PUBLISHED)


def on_own_entry(user_id: uuid.UUID, drafts: bool) -> ColumnElement[bool]:
    """For a query with Photo: on an entry of a diary of theirs that is in the export."""
    return (
        exists()
        .where(
            EntryPhoto.photo_id == Photo.id,
            Entry.id == EntryPhoto.entry_id,
            Diary.id == Entry.diary_id,
            owned(user_id),
            entries_in(drafts),
        )
        .correlate(Photo)
    )


def other_photos(user_id: uuid.UUID, drafts: bool) -> ColumnElement[bool]:
    """For a query with Photo: theirs, and in none of the diaries' files. One that is only on a
    draft is here when drafts are left out."""
    return and_(in_library(user_id), READABLE, ~on_own_entry(user_id, drafts))


READABLE = and_(Photo.deleted_at.is_(None), Photo.dek_ciphertext.is_not(None))


async def export_zone(db: AsyncSession, user_id: uuid.UUID) -> tzinfo:
    return await photo_zone(db, user_id) or UTC


async def first_days(
    db: AsyncSession, user_id: uuid.UUID, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, date]:
    """The first day each photo is on, over all their diaries, so that it has one name in
    every file. Whose day it is, not when the photo was taken."""
    rows = await db.execute(
        select(EntryPhoto.photo_id, func.min(Entry.entry_date))
        .join(Entry, Entry.id == EntryPhoto.entry_id)
        .join(Diary, Diary.id == Entry.diary_id)
        .where(among(EntryPhoto.photo_id, ids), owned(user_id), Entry.deleted_at.is_(None))
        .group_by(EntryPhoto.photo_id)
    )
    return {photo_id: day for photo_id, day in rows}


def is_clean_copy(photo: Photo, user_id: uuid.UUID) -> bool:
    return photo.user_id != user_id


def photo_type(photo: Photo, user_id: uuid.UUID) -> str:
    mime = photo.mime_type or "image/jpeg"
    if is_clean_copy(photo, user_id) and mime in ("image/heic", "image/heif"):
        return "image/jpeg"  # as services/photos.py make_save_copy makes it
    return mime


def photo_name(photo: Photo, user_id: uuid.UUID, zone: tzinfo, day: date | None) -> str:
    """Theirs by when it was taken. Anybody else's by the entry's *day*, which says nothing
    about the photo."""
    if is_clean_copy(photo, user_id):
        stem = f"{day}" if day else "No date"
    elif photo.taken_at:
        stem = f"{photo.taken_at.astimezone(zone):%Y-%m-%d %H.%M.%S}"
    else:
        stem = "No date"
    ending = ENDING.get(photo_type(photo, user_id), "jpg")
    return f"{stem} {photo.id.hex[:8]}.{ending}"


def _name(user: User | None) -> str:
    return member_name(user)


def _gif(slug: str | None) -> str | None:
    return GIF_PAGE + slug if slug else None


def _float(n: Any) -> float | None:
    return None if n is None else float(n)


async def _account(db: AsyncSession, user: User) -> AccountX:
    days = await db.scalars(
        select(SpecialDayChoice)
        .where(SpecialDayChoice.user_id == user.id)
        .order_by(SpecialDayChoice.day, SpecialDayChoice.id)
    )
    agreed = await db.scalars(
        select(AgreementAcceptance)
        .where(AgreementAcceptance.user_id == user.id)
        .order_by(AgreementAcceptance.accepted_at)
    )
    messages = await db.scalars(
        select(DeveloperMessage)
        .where(DeveloperMessage.user_id == user.id)
        .order_by(DeveloperMessage.created_at)
    )
    return AccountX(
        name=user.display_name,
        email=user.email,
        email_confirmed_at=user.email_verified_at,
        plan=user.subscription_tier,
        since=user.created_at,
        temperature_unit=user.temperature_unit,
        theme=user.theme,
        icon=user.avatar_icon,
        notices_for_comments=user.notify_comments,
        notices_for_reactions=user.notify_reactions,
        notices_from_the_diary=user.notify_diary,
        weekly_round_up=user.notify_roundup,
        email_before_an_entry_shares_itself=user.notify_self_share,
        gifs_by_themselves=user.show_gifs,
        friends=[_name(friend) for friend in await friends_of(db, user.id)],
        special_days=[
            SpecialDayX(day=d.day, diary_id=d.diary_id, on=d.is_on, skipped_on=d.skipped_on)
            for d in days
        ],
        agreed_to=[
            AgreedX(terms=a.terms_version, change=a.change_version, at=a.accepted_at)
            for a in agreed
        ],
        messages_to_us=[MessageX(text=m.body, sent_at=m.created_at) for m in messages],
    )


async def _names(db: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    people = await db.scalars(select(User).where(among(User.id, ids)))
    return {person.id: _name(person) for person in people}


async def entries_of(
    db: AsyncSession,
    diary_id: uuid.UUID,
    drafts: bool,
    first: date | None = None,
    until: date | None = None,
) -> list[EntryX]:
    """By day. From *first*, and before *until*."""
    days = [Entry.entry_date >= first] if first else []
    days += [Entry.entry_date < until] if until else []
    entries = list(
        await db.scalars(
            select(Entry)
            .where(Entry.diary_id == diary_id, entries_in(drafts), *days)
            .options(
                selectinload(Entry.events),
                selectinload(Entry.enrichments),
                selectinload(Entry.tag_rows),
                selectinload(Entry.entry_photos).selectinload(EntryPhoto.photo),
            )
            .order_by(Entry.entry_date, Entry.created_at, Entry.id)
        )
    )
    ids = [e.id for e in entries]
    comments: dict[uuid.UUID, list[CommentX]] = defaultdict(list)
    reactions: dict[uuid.UUID, list[ReactionX]] = defaultdict(list)
    mentions: dict[uuid.UUID, list[str]] = defaultdict(list)
    for m in await db.scalars(
        select(CommentMention)
        .join(EntryComment, EntryComment.id == CommentMention.comment_id)
        .where(among(EntryComment.entry_id, ids))
        .order_by(CommentMention.name)
    ):
        mentions[m.comment_id].append(m.name)
    on_comments: dict[uuid.UUID, list[CommentReactionX]] = defaultdict(list)
    for liked, by in await db.execute(
        select(CommentReaction, User)
        .join(User, User.id == CommentReaction.user_id)
        .join(EntryComment, EntryComment.id == CommentReaction.comment_id)
        .where(among(EntryComment.entry_id, ids))
        .order_by(CommentReaction.reacted_at, CommentReaction.user_id)
    ):
        on_comments[liked.comment_id].append(
            CommentReactionX(by=_name(by), kind=liked.kind, at=liked.reacted_at)
        )
    for c, by in await db.execute(
        select(EntryComment, User)
        .join(User, User.id == EntryComment.user_id)
        .where(among(EntryComment.entry_id, ids))
        .order_by(EntryComment.created_at, EntryComment.id)
    ):
        comments[c.entry_id].append(
            CommentX(
                id=c.id,
                reply_to=c.reply_to_id,
                by=_name(by),
                at=c.created_at,
                text=c.body,
                gif=_gif(c.gif_slug),
                mentions=mentions[c.id],
                reactions=on_comments[c.id],
            )
        )
    for r, by in await db.execute(
        select(EntryReaction, User)
        .join(User, User.id == EntryReaction.user_id)
        .where(among(EntryReaction.entry_id, ids))
        .order_by(EntryReaction.reacted_at, EntryReaction.user_id)
    ):
        reactions[r.entry_id].append(ReactionX(by=_name(by), kind=r.kind, at=r.reacted_at))
    makers = await _names(db, {e.created_by_user_id for e in entries if e.created_by_user_id})

    def one(e: Entry) -> EntryX:
        weather = [
            ViewerWeather.model_validate(
                {"date": f"{x.captured_for_at:%Y-%m-%d}" if x.captured_for_at else None}
                | x.payload
            )
            for x in e.enrichments
            if x.kind == "weather"
        ]
        photos = [p.id for p in photos_in_order(e) if p.dek_ciphertext is not None]
        maker = makers.get(e.created_by_user_id) if e.created_by_user_id else None
        made_by = "Perfect Day" if e.created_by == "auto" else maker or "Someone"
        return EntryX(
            id=e.id,
            day=e.entry_date,
            last_day=e.entry_end_date,
            title=e.title,
            text=e.body_markdown,
            status=e.status,  # type: ignore[arg-type]  # the table allows only these three
            made_by=made_by,
            created_at=e.created_at,
            updated_at=e.updated_at,
            published_at=e.published_at,
            time_zone=e.tz_override,
            place=e.location_name,
            place_from=e.location_source,  # type: ignore[arg-type]  # as the table allows
            place_far=e.location_far,
            lat=_float(e.lat),
            lon=_float(e.lon),
            weather=sorted(weather, key=lambda w: w.date or ""),
            tagged=[_name(t.user) for t in e.tag_rows],
            photo_ids=photos,
            events=[_event(v) for v in sorted(e.events, key=_when)],
            comments=comments[e.id],
            reactions=reactions[e.id],
        )

    return [one(e) for e in entries]


def _when(event: Any) -> tuple[bool, datetime | None, str]:
    at = event.occurred_at
    return (at is None, at or datetime.min.replace(tzinfo=UTC), str(event.id))


def _event(event: Any) -> EventX:
    """Without the guests: their names and addresses are theirs."""
    p = event.payload or {}
    return EventX(
        title=p.get("summary") or "",
        starts_at=event.occurred_at,
        ends_at=event.ends_at,
        place=p.get("location") or "",
        notes=p.get("description") or "",
        source=event.source,
    )


async def _wish_lists(db: AsyncSession, diary_id: uuid.UUID) -> list[WishListX]:
    lists = await db.scalars(
        select(WishList)
        .where(WishList.diary_id == diary_id)
        .options(selectinload(WishList.items).selectinload(WishListItem.claims))
        .order_by(WishList.list_date, WishList.id)
    )
    found = list(lists)
    names = await _names(
        db, {c.user_id for w in found for i in w.items for c in i.claims if c.user_id}
    )
    return [
        WishListX(
            id=w.id,
            title=w.title,
            day=w.list_date,
            list_link=w.pasted_list_url,
            status=w.status,
            published_at=w.published_at,
            gifts=[
                GiftX(
                    name=i.name,
                    link=i.url,
                    note=i.note,
                    several_can_give_it=i.many,
                    claimed_by=[
                        names.get(c.user_id, "Someone") if c.user_id else c.name or "Someone"
                        for c in i.claims
                    ],
                )
                for i in sorted(w.items, key=lambda i: i.position)
            ],
        )
        for w in found
    ]


async def _invitations(db: AsyncSession, diary_id: uuid.UUID) -> list[InvitationX]:
    parties = list(
        await db.scalars(
            select(Party)
            .where(Party.diary_id == diary_id)
            .options(
                selectinload(Party.rsvps).selectinload(PartyRsvp.poll_answers),
                selectinload(Party.questions).selectinload(PartyQuestion.choices),
            )
            .order_by(Party.party_date, Party.id)
        )
    )
    names = await _names(db, {r.user_id for p in parties for r in p.rsvps if r.user_id})

    def answers(p: Party) -> list[AnswerX]:
        asked = {q.id: (q.position, q.prompt) for q in p.questions}
        labels = {c.id: c.label for q in p.questions for c in q.choices}
        return [
            AnswerX(
                name=names.get(r.user_id, "Someone") if r.user_id else r.name or "Someone",
                answer=r.answer,
                adults=r.adults,
                children=r.children,
                poll=[
                    PollAnswerX(
                        question=asked[a.question_id][1],
                        answer=(labels.get(a.choice_id) if a.choice_id else a.text) or "",
                    )
                    for a in sorted(r.poll_answers, key=lambda a: asked[a.question_id][0])
                ],
            )
            for r in p.rsvps
        ]

    return [
        InvitationX(
            id=p.id,
            title=p.title,
            day=p.party_date,
            starts=p.start_time,
            ends=p.end_time,
            place=p.place,
            address=p.address,
            note=p.note,
            answer_by=p.rsvp_by,
            wish_list_id=p.wish_list_id,
            no_gifts=p.no_gifts,
            status=p.status,
            published_at=p.published_at,
            cancelled_at=p.cancelled_at,
            answers=answers(p),
        )
        for p in parties
    ]


def _without_addresses(condition: Any) -> Any:
    """A rule can be about who is invited to an event: that is somebody's email address."""
    if isinstance(condition, list):
        return [_without_addresses(one) for one in condition]
    if not isinstance(condition, dict):
        return condition
    if condition.get("field") == "attendee_email":
        return condition | {"value": "(an email address, left out)"}
    return {key: _without_addresses(value) for key, value in condition.items()}


async def _diary(db: AsyncSession, diary: Diary, drafts: bool, photo_ids: set[uuid.UUID]) -> DiaryX:
    people = await db.execute(
        select(User, DiaryPermission.role)
        .join(DiaryPermission, DiaryPermission.user_id == User.id)
        .where(DiaryPermission.diary_id == diary.id)
        .order_by(DiaryPermission.created_at, User.id)
    )
    rules = await db.scalars(
        select(AutoCreationRule)
        .where(AutoCreationRule.diary_id == diary.id)
        .order_by(AutoCreationRule.created_at, AutoCreationRule.id)
    )
    entries = await entries_of(db, diary.id, drafts)
    photo_ids.update(photo for e in entries for photo in e.photo_ids)
    return DiaryX(
        id=diary.id,
        name=diary.name,
        about=diary.subject_name,
        relation=diary.subject_relation,
        birth_date=diary.birth_date,
        voice=diary.voice_override,
        tone=diary.tone_hint,
        time_zone=diary.timezone,
        home=diary.location_name,
        home_lat=_float(diary.lat),
        home_lon=_float(diary.lon),
        reads_the_calendar=diary.scan_enabled,
        reads_it_every_minutes=diary.scan_interval_minutes,
        cover_photo_id=diary.cover_photo_id,
        created_at=diary.created_at,
        people=[PersonX(name=_name(person), role=role) for person, role in people],
        rules=[
            RuleX(
                name=r.name,
                on=r.enabled,
                made_by=r.source,
                condition=_without_addresses(r.condition),
                options=r.options,
                created_at=r.created_at,
            )
            for r in rules
        ],
        entries=entries,
        wish_lists=await _wish_lists(db, diary.id),
        invitations=await _invitations(db, diary.id),
    )


async def _comments_elsewhere(db: AsyncSession, user_id: uuid.UUID) -> list[OwnCommentX]:
    rows = await db.execute(
        select(EntryComment, Entry.entry_date, Diary.name, _in_diary(user_id))
        .join(Entry, Entry.id == EntryComment.entry_id)
        .join(Diary, Diary.id == Entry.diary_id)
        .where(EntryComment.user_id == user_id, Diary.owner_user_id != user_id, _known_to(user_id))
        .order_by(EntryComment.created_at, EntryComment.id)
    )
    return [
        OwnCommentX(
            entry_date=day,
            diary=name if inside else None,
            at=c.created_at,
            text=c.body,
            gif=_gif(c.gif_slug),
        )
        for c, day, name, inside in rows
    ]


async def _photos(
    db: AsyncSession, user_id: uuid.UUID, zone: tzinfo, wanted: ColumnElement[bool]
) -> list[PhotoX]:
    photos = list(
        await db.scalars(
            select(Photo)
            .where(wanted, READABLE)
            .order_by(Photo.taken_at.nulls_last(), Photo.created_at, Photo.id)
        )
    )
    days = await first_days(db, user_id, [p.id for p in photos if is_clean_copy(p, user_id)])

    def one(p: Photo) -> PhotoX:
        yours = not is_clean_copy(p, user_id)
        return PhotoX(
            id=p.id,
            file=photo_name(p, user_id, zone, days.get(p.id)),
            yours=yours,
            type=photo_type(p, user_id),
            bytes=p.bytes if yours else None,
            taken_at=p.taken_at if yours else None,
            camera_said=p.own_taken_at if yours and p.date_changed else None,
            lat=_float(p.lat) if yours else None,
            lon=_float(p.lon) if yours else None,
            added_at=p.created_at if yours else None,
        )

    # Somebody else's by name: their place in the order would tell when they were taken.
    found = [one(p) for p in photos]
    return [x for x in found if x.yours] + sorted(
        (x for x in found if not x.yours), key=lambda x: x.file
    )


async def build(db: AsyncSession, user: User, choices: Choices) -> Export:
    zone = await export_zone(db, user.id)
    mine = await db.scalars(
        select(Diary)
        .where(Diary.id.in_(choices.diary_ids), owned(user.id))
        .order_by(Diary.created_at, Diary.id)
    )
    photo_ids: set[uuid.UUID] = set()
    diaries = [await _diary(db, diary, choices.drafts, photo_ids) for diary in list(mine)]
    wanted: ColumnElement[bool] = among(Photo.id, photo_ids)
    if choices.other_photos:
        wanted = or_(wanted, other_photos(user.id, choices.drafts))
    return Export(
        made_at=datetime.now(UTC),
        time_zone=str(zone),
        account=await _account(db, user) if choices.account else None,
        diaries=diaries,
        photos=await _photos(db, user.id, zone, wanted),
        comments_elsewhere=await _comments_elsewhere(db, user.id) if choices.account else [],
    )
