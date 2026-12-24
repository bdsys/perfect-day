"""Phone notices to family: "A new entry from Dad".

Worked out every 2 minutes from the entries themselves, by the Feed's own rule for what is
new to a person (`app/services/feed.py`), so an entry unpublished, deleted or seen meanwhile,
or a person removed from the diary, needs no clean-up: it is no longer in the answer. That
rule also leaves out drafts and whatever the person published or wrote. Photos added later to
an entry they have seen are not a new entry and send nothing. An entry that is "Just for us"
is told to editors only; others hear of it when it is shared with everyone, as published then.

- One notice per sitting: wait until nothing was published in the diary for SETTLE (at most
  MAX_WAIT after the first), then stay quiet about it for GAP.
- Never in the person's quiet hours; then in the morning.
- Noted as told, and committed, before sending: a crash can lose a notice, never repeat one.
- A subscription lives as long as the sign-in it was made in, and while the person follows
  a diary (`forget_ended`).

The notice names the diary's keeper as the Feed does and says nothing else.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta

import httpx
import structlog
from sqlalchemy import ColumnElement, delete, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import deletion_state
from app.models import (
    Diary,
    DiaryPermission,
    Entry,
    NotificationPreferences,
    PushSubscription,
    RefreshToken,
    User,
)
from app.services import web_push
from app.services.email.roundup import zone_for
from app.services.entry_access import FINISHED
from app.services.feed import new_entries

log = structlog.get_logger()

SETTLE = timedelta(minutes=10)
MAX_WAIT = timedelta(minutes=30)
GAP = timedelta(hours=3)
WINDOW = timedelta(hours=24)
RETRY = timedelta(minutes=15)
# The defaults of `notification_preferences`, for a person who has no row there.
QUIET_START = time(20, 0)
QUIET_END = time(7, 0)
NAME_MAX = 60


# ---------------------------------------------------------------------------
# Which browsers
# ---------------------------------------------------------------------------


def session_lives() -> ColumnElement[bool]:
    """The sign-in a subscription was made in was not ended. Every way of ending one (sign
    out, everywhere, a password reset, deleting the account) revokes its refresh tokens; a
    session that only ran out still counts."""
    return exists().where(
        RefreshToken.family_id == PushSubscription.session_family_id,
        RefreshToken.user_id == PushSubscription.user_id,
        RefreshToken.revoked_at.is_(None),
    )


async def forget_ended(db: AsyncSession) -> int:
    """Delete the subscriptions of ended sessions, and of people no diary is shared with any
    more. A diary in the trash still counts: restoring it brings the person back."""
    follows = exists().where(
        DiaryPermission.user_id == PushSubscription.user_id,
        Diary.id == DiaryPermission.diary_id,
        Diary.owner_user_id != PushSubscription.user_id,
    )
    result = await db.execute(
        delete(PushSubscription)
        .where(or_(~session_lives(), ~follows))
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    return getattr(result, "rowcount", 0) or 0


# ---------------------------------------------------------------------------
# Whom, and when
# ---------------------------------------------------------------------------


async def people_with_news(db: AsyncSession, now: datetime) -> list[uuid.UUID]:
    """People with a subscription and something published lately they weren't told of. A
    cheap first look; `claim` applies the full rules."""
    rows = await db.scalars(
        select(PushSubscription.user_id)
        .distinct()
        .join(DiaryPermission, DiaryPermission.user_id == PushSubscription.user_id)
        .join(Entry, Entry.diary_id == DiaryPermission.diary_id)
        .where(Entry.status.in_(FINISHED), *_untold(now))
    )
    return list(rows.all())


def _untold(now: datetime) -> list[ColumnElement[bool]]:
    return [
        Entry.published_at > now - WINDOW,
        or_(
            DiaryPermission.entries_notified_at.is_(None),
            Entry.published_at > DiaryPermission.entries_notified_at,
        ),
        or_(DiaryPermission.notify_after.is_(None), DiaryPermission.notify_after <= now),
    ]


def in_quiet_hours(local: time, start: time, end: time) -> bool:
    if start <= end:
        return start <= local < end
    return local >= start or local < end


async def _quiet_now(db: AsyncSession, user: User, now: datetime) -> bool:
    prefs = await db.get(NotificationPreferences, user.id)
    start = prefs.quiet_hours_start if prefs else QUIET_START
    end = prefs.quiet_hours_end if prefs else QUIET_END
    local = now.astimezone(await zone_for(db, user))
    return in_quiet_hours(local.time(), start, end)


# ---------------------------------------------------------------------------
# What
# ---------------------------------------------------------------------------


def title_for(display_name: str | None, several: bool) -> str:
    name = " ".join((display_name or "").split())
    if len(name) > NAME_MAX:
        name = name[: NAME_MAX - 1].rstrip() + "…"
    what = "New entries" if several else "A new entry"
    return f"{what} from {name}" if name else f"{what} on Perfect Day"


@dataclass
class Told:
    """One diary in a notice, and what to put back if no phone could be reached."""

    permission_id: uuid.UUID
    newest: datetime
    before: datetime | None


@dataclass
class Notice:
    title: str
    newest: datetime
    diaries: list[Told] = field(default_factory=list)


async def claim(db: AsyncSession, user_id: uuid.UUID, now: datetime) -> list[Notice]:
    """What to tell *user_id* right now, one notice per keeper, noted as told and committed."""
    user = await db.get(User, user_id, populate_existing=True)
    if user is None or deletion_state(user, now) != "active" or await _quiet_now(db, user, now):
        return []
    since = await db.scalar(
        select(func.min(PushSubscription.created_at)).where(
            PushSubscription.user_id == user_id, session_lives()
        )
    )
    if since is None:
        return []
    # Two workers never tell the same thing: the second skips the rows the first holds.
    held = {
        p.id: p
        for p in await db.scalars(
            select(DiaryPermission)
            .where(DiaryPermission.user_id == user_id)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
    }
    first, last = func.min(Entry.published_at), func.max(Entry.published_at)
    stmt = new_entries(
        select(DiaryPermission.id, Diary.owner_user_id, func.count(), first, last), user_id, now
    ).where(
        *_untold(now),
        Entry.published_at > since,
        DiaryPermission.id.in_(held),
        DiaryPermission.notifications_muted.is_(False),
        Diary.notifications_muted.is_(False),
    )
    rows = await db.execute(stmt.group_by(DiaryPermission.id, Diary.owner_user_id))
    by_keeper: dict[uuid.UUID, tuple[int, list[Told]]] = {}
    for permission_id, owner_id, count, oldest, newest in rows.all():
        if newest > now - SETTLE and oldest > now - MAX_WAIT:
            continue  # still at it
        permission = held[permission_id]
        total, diaries = by_keeper.get(owner_id, (0, []))
        diaries.append(Told(permission_id, newest, permission.entries_notified_at))
        by_keeper[owner_id] = (total + count, diaries)
        permission.entries_notified_at = newest
        permission.notify_after = now + GAP
    names: dict[uuid.UUID, str | None] = {}
    if by_keeper:
        people = await db.execute(select(User.id, User.display_name).where(User.id.in_(by_keeper)))
        names = {owner_id: name for owner_id, name in people.all()}
    await db.commit()
    return [
        Notice(title_for(names.get(owner_id), total > 1), max(d.newest for d in diaries), diaries)
        for owner_id, (total, diaries) in by_keeper.items()
    ]


async def _put_back(db: AsyncSession, notice: Notice, now: datetime) -> None:
    """No phone could be reached, for a reason that may pass: try again a little later."""
    for told in notice.diaries:
        await db.execute(
            update(DiaryPermission)
            .where(
                DiaryPermission.id == told.permission_id,
                DiaryPermission.entries_notified_at == told.newest,
            )
            .values(entries_notified_at=told.before, notify_after=now + RETRY)
            .execution_options(synchronize_session=False)
        )
    await db.commit()


async def tell(
    db: AsyncSession, client: httpx.AsyncClient, user_id: uuid.UUID, now: datetime
) -> Counter[str]:
    """Send what is due to one person, on every phone they turned on before it was published."""
    counts: Counter[str] = Counter()
    for notice in await claim(db, user_id, now):
        phones = (
            await db.scalars(
                select(PushSubscription).where(
                    PushSubscription.user_id == user_id,
                    PushSubscription.created_at < notice.newest,
                    session_lives(),
                )
            )
        ).all()
        # No transaction while the push services answer.
        await db.commit()
        results = await asyncio.gather(
            *(
                web_push.send(
                    client,
                    endpoint=p.endpoint,
                    p256dh=p.p256dh,
                    auth=p.auth,
                    title=notice.title,
                )
                for p in phones
            )
        )
        gone = [p.id for p, r in zip(phones, results, strict=True) if r.kind == "gone"]
        if gone:
            await db.execute(delete(PushSubscription).where(PushSubscription.id.in_(gone)))
            await db.commit()
        kinds = Counter(r.kind for r in results)
        counts.update(kinds)
        for r in results:
            if r.kind in ("retry", "failed"):
                log.warning("push_send_failed", relay=r.relay, code=r.code, again=r.kind == "retry")
        if kinds["retry"] and not kinds["sent"]:
            await _put_back(db, notice, now)
    return counts
