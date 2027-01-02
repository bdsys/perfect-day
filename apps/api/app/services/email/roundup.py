"""The weekly round-up email (row 127).

Saturday 09:00-11:59 in the person's time zone (R22), one email per person covering every diary
they keep or follow, and only when something is new. It names keepers and counts things:
never a diary's name, an entry's title, text or place, or a photo (Resend keeps a copy of
every email for 30 days).

- Keeper (owner, or an editor while the owner's plan allows editors): drafts made in the last
  7 days that are still drafts, and comments made in the last 7 days by other people on the
  diary's entries.
- Family (everyone else in the diary): published entries new to them by the Feed's rule (row
  121), and those entries' photos.
- What the person did themselves never counts.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from urllib.parse import urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import deletion_state
from app.core.config import get_settings
from app.models import (
    Diary,
    DiaryPermission,
    Entry,
    EntryComment,
    EntryPhoto,
    NotificationPreferences,
    Photo,
    User,
)
from app.services.email.outbox import ROUNDUP, enqueue
from app.services.email.templates import Rendered, RoundupLine, weekly_roundup
from app.services.entry_access import finished_for
from app.services.feed import new_entries
from app.services.profile import member_name
from app.services.sharing import may_edit_diary

DEFAULT_ZONE = "America/Los_Angeles"
SEND_DAY = 5  # Saturday (datetime.weekday); Andrew, 2026-12-24: no email on a Sunday
# 09:00-11:59: a beat down for a Saturday-morning deploy costs a late email, not the week.
SEND_HOURS = range(9, 12)
WEEK = timedelta(days=7)
# Not 7: when the clocks go forward, next Saturday's 09:00 comes 6 days 23 hours later.
# Also what keeps it to one email across the three-hour window.
RESEND_GAP = timedelta(days=6)
# A display name is anyone's to choose: one that looks like a link, or runs on, is "Someone".
NAME_MAX = 60


# ---------------------------------------------------------------------------
# When
# ---------------------------------------------------------------------------


def _zone(name: str | None) -> ZoneInfo | None:
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


async def zone_for(db: AsyncSession, user: User) -> ZoneInfo:
    """The person's time zone: theirs from the browser, else their first diary's (owned,
    then followed, oldest first), else America/Los_Angeles."""
    saved = await db.scalar(
        select(NotificationPreferences.timezone).where(NotificationPreferences.user_id == user.id)
    )
    owned = await db.scalar(
        select(Diary.timezone)
        .where(Diary.owner_user_id == user.id, Diary.deleted_at.is_(None))
        .order_by(Diary.created_at, Diary.id)
        .limit(1)
    )
    followed = await db.scalar(
        select(Diary.timezone)
        .join(DiaryPermission, DiaryPermission.diary_id == Diary.id)
        .where(DiaryPermission.user_id == user.id, Diary.deleted_at.is_(None))
        .order_by(Diary.created_at, Diary.id)
        .limit(1)
    )
    for name in (saved, owned, followed):
        zone = _zone(name)
        if zone is not None:
            return zone
    return ZoneInfo(DEFAULT_ZONE)


def _sending_hour(local: datetime) -> bool:
    return local.weekday() == SEND_DAY and local.hour in SEND_HOURS


def _sending_hour_somewhere(now: datetime) -> bool:
    """Whether it is Saturday 09:00-11:59 in any time zone (UTC-12 to UTC+14, quarter hours)."""
    return any(
        _sending_hour(now + timedelta(minutes=m)) for m in range(-12 * 60, 14 * 60 + 1, 15)
    )


def _still_due(user: User, now: datetime) -> bool:
    return (
        user.notify_roundup
        and not user.is_admin
        and deletion_state(user, now) == "active"
        and (user.roundup_sent_at is None or user.roundup_sent_at < now - RESEND_GAP)
    )


async def due_user_ids(db: AsyncSession, now: datetime) -> list[uuid.UUID]:
    """People whose local time is Saturday 09:00-11:59, with the round-up on, not pending
    deletion or blocked, not the admin panel's login, and not sent one in the last 6 days."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if not _sending_hour_somewhere(now):
        return []
    users = await db.scalars(
        select(User)
        .where(
            User.notify_roundup.is_(True),
            # Spec: the admin panel's own login is not a Perfect Day account.
            User.is_admin.is_(False),
            # deletion_state(user) == "active", as SQL.
            User.deleted_at.is_(None),
            User.hard_delete_after.is_(None),
            or_(User.roundup_sent_at.is_(None), User.roundup_sent_at < now - RESEND_GAP),
        )
        .order_by(User.created_at, User.id)
    )
    due = []
    for user in users.all():
        if _sending_hour(now.astimezone(await zone_for(db, user))):
            due.append(user.id)
    return due


# ---------------------------------------------------------------------------
# What
# ---------------------------------------------------------------------------


@dataclass
class Tally:
    """Counts for one diary, or summed over several (`diaries`: how many have news)."""

    diaries: int = 0
    entries: int = 0
    photos: int = 0
    drafts: int = 0
    comments: int = 0

    def has_news(self) -> bool:
        return bool(self.entries or self.drafts or self.comments)

    def add(self, other: Tally) -> None:
        self.diaries += 1
        self.entries += other.entries
        self.photos += other.photos
        self.drafts += other.drafts
        self.comments += other.comments


def _n(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _parts(t: Tally) -> list[str]:
    parts = []
    if t.entries:
        s = _n(t.entries, "new entry", "new entries")
        if t.photos:
            s += " and " + _n(t.photos, "photo", "photos")
        parts.append(s)
    if t.drafts:
        parts.append(_n(t.drafts, "draft waiting", "drafts waiting"))
    if t.comments:
        parts.append(_n(t.comments, "new comment", "new comments"))
    return parts


def keeper_name(user: User) -> str:
    """`member_name`, but "Someone" for a name with a link in it or over 60 characters:
    the round-up goes to people's inboxes, so it carries no link a member typed."""
    name = " ".join(member_name(user).split())
    lowered = name.casefold()
    if "://" in lowered or lowered.startswith("www.") or len(name) > NAME_MAX:
        return "Someone"
    return name


def compose_lines(own: Tally, others: Sequence[tuple[User, Tally]]) -> list[RoundupLine]:
    """One line per other keeper ("From {name}: ..."), sorted by name, then one for the
    person's own diaries. Names only the keepers; empty when nothing is new."""
    named = [(keeper_name(owner), owner.id, t) for owner, t in others]
    lines = []
    for name, _, t in sorted(named, key=lambda x: (x[0].casefold(), str(x[1]))):
        if parts := _parts(t):
            lines.append(RoundupLine(f"From {name}: {', '.join(parts)}."))
    if parts := _parts(own):
        who = "Your diary" if own.diaries <= 1 else f"Your {own.diaries} diaries"
        lines.append(RoundupLine(f"{who}: {', '.join(parts)}."))
    return lines


async def _per_diary(db: AsyncSession, stmt) -> dict[uuid.UUID, int]:
    return {diary_id: n for diary_id, n in (await db.execute(stmt)).all()}


async def lines_for(db: AsyncSession, user: User, now: datetime) -> list[RoundupLine]:
    """The round-up's lines for *user*; empty means no email this week."""
    uid, since = user.id, now - WEEK

    owned = set(
        (
            await db.scalars(
                select(Diary.id).where(Diary.owner_user_id == uid, Diary.deleted_at.is_(None))
            )
        ).all()
    )
    shared = (
        await db.execute(
            select(Diary.id, Diary.owner_user_id, may_edit_diary(uid))
            .join(DiaryPermission, DiaryPermission.diary_id == Diary.id)
            .where(
                DiaryPermission.user_id == uid,
                Diary.deleted_at.is_(None),
                Diary.owner_user_id != uid,
            )
        )
    ).all()
    owner_of = {diary_id: owner_id for diary_id, owner_id, _ in shared}
    # What they can do now, not the stored role: an editor whose owner left Family views.
    kept = owned | {diary_id for diary_id, _, may_edit in shared if may_edit}

    drafts: dict[uuid.UUID, int] = {}
    comments: dict[uuid.UUID, int] = {}
    if kept:
        drafts = await _per_diary(
            db,
            select(Entry.diary_id, func.count())
            .where(
                Entry.diary_id.in_(kept),
                Entry.status == "draft",
                Entry.deleted_at.is_(None),
                Entry.created_at > since,
                Entry.created_at <= now,
                # A draft the person wrote by hand isn't news to them. NULL: the AI's.
                Entry.created_by_user_id.is_distinct_from(uid),
            )
            .group_by(Entry.diary_id),
        )
        comments = await _per_diary(
            db,
            select(Entry.diary_id, func.count())
            .select_from(EntryComment)
            .join(Entry, Entry.id == EntryComment.entry_id)
            .join(Diary, Diary.id == Entry.diary_id)
            .where(
                Entry.diary_id.in_(kept),
                finished_for(uid),
                Entry.deleted_at.is_(None),
                EntryComment.created_at > since,
                EntryComment.created_at <= now,
                EntryComment.user_id != uid,
            )
            .group_by(Entry.diary_id),
        )

    viewer = ~may_edit_diary(uid)
    new_per_diary = new_entries(select(Entry.diary_id, func.count()), uid, now).where(viewer)
    entries = await _per_diary(db, new_per_diary.group_by(Entry.diary_id))
    photos: dict[uuid.UUID, int] = {}
    if entries:
        new_ids = new_entries(select(Entry.id), uid, now).where(viewer)
        photos = await _per_diary(
            db,
            select(Entry.diary_id, func.count())
            .select_from(EntryPhoto)
            .join(Entry, Entry.id == EntryPhoto.entry_id)
            .join(Photo, Photo.id == EntryPhoto.photo_id)
            .where(EntryPhoto.entry_id.in_(new_ids), Photo.deleted_at.is_(None))
            .group_by(Entry.diary_id),
        )

    own = Tally()
    by_owner: dict[uuid.UUID, Tally] = {}
    for diary_id in owned | owner_of.keys():
        t = Tally(
            entries=entries.get(diary_id, 0),
            photos=photos.get(diary_id, 0),
            drafts=drafts.get(diary_id, 0),
            comments=comments.get(diary_id, 0),
        )
        if not t.has_news():
            continue
        if diary_id in owned:
            own.add(t)
        else:
            by_owner.setdefault(owner_of[diary_id], Tally()).add(t)

    owners = {}
    if by_owner:
        owners = {
            u.id: u for u in (await db.scalars(select(User).where(User.id.in_(by_owner)))).all()
        }
    return compose_lines(own, [(owners[oid], t) for oid, t in by_owner.items() if oid in owners])


# ---------------------------------------------------------------------------
# Unsubscribe (one click, RFC 8058)
# ---------------------------------------------------------------------------


def _unsubscribe_key() -> bytes:
    return HKDF(
        algorithm=SHA256(), length=32, salt=None, info=b"email-unsubscribe"
    ).derive(bytes.fromhex(get_settings().master_secret))


def unsubscribe_token(user_id: uuid.UUID) -> str:
    """HMAC-SHA256 of the user id: lets a link turn one kind of email off without signing in."""
    digest = hmac.new(_unsubscribe_key(), user_id.bytes, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def check_unsubscribe(user_id: uuid.UUID, token: str) -> bool:
    return hmac.compare_digest(unsubscribe_token(user_id).encode(), token.encode())


def unsubscribe_links(
    user_id: uuid.UUID, which: Literal["roundup", "share"]
) -> tuple[str, dict[str, str]]:
    """The page that turns one kind of email off, and the headers for the mail app's button."""
    settings = get_settings()
    values = {"u": str(user_id), "t": unsubscribe_token(user_id)}
    query = urlencode(values if which == "roundup" else {**values, "k": which})
    headers = {
        "List-Unsubscribe": f"<{settings.api_base_url.rstrip('/')}/v1/email/unsubscribe?{query}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }
    return f"{settings.web_base_url.rstrip('/')}/unsubscribe?{query}", headers


# ---------------------------------------------------------------------------
# The email
# ---------------------------------------------------------------------------


def roundup_email(user_id: uuid.UUID, lines: list[RoundupLine]) -> tuple[Rendered, dict[str, str]]:
    """The rendered round-up and its one-click unsubscribe headers. Links carry the
    person's id and token only: no diary ids."""
    if not lines:
        raise ValueError("a round-up needs at least one line")
    unsubscribe_link, headers = unsubscribe_links(user_id, "roundup")
    web = get_settings().web_base_url.rstrip("/")
    return weekly_roundup(lines, f"{web}/", unsubscribe_link), headers


async def queue_roundup(db: AsyncSession, user_id: uuid.UUID, now: datetime) -> bool:
    """Queue this week's round-up for one person, if they are still due and something is
    new, and mark it sent, in one transaction. Never sends: `dispatch_email` does.
    Returns whether a row was queued."""
    user = await db.get(User, user_id, with_for_update=True, populate_existing=True)
    if user is None or not _still_due(user, now):
        await db.commit()
        return False
    lines = await lines_for(db, user, now)
    if not lines:
        await db.commit()
        return False
    rendered, headers = roundup_email(user.id, lines)
    await enqueue(
        db, user_id=user.id, to=user.email, kind=ROUNDUP, rendered=rendered, headers=headers
    )
    user.roundup_sent_at = now
    await db.commit()
    return True
