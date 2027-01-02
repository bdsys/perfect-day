"""The email before entries share themselves (row 169; Andrew, 2027-01-01): for a parent who
doesn't open the app in those 24 hours, where the banner would tell them.

One email per person for all that started together, 15 minutes after the last change, to the
diary's owner and editors. It counts, and names the time; never a diary, a title or an entry's
id, like the round-up: Resend keeps a copy for 30 days. Its link opens the page with the banner.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import deletion_state
from app.core.config import get_settings
from app.models import Diary, DiaryPermission, Entry, EntrySelfShare, User
from app.services.email.outbox import SELF_SHARE, enqueue
from app.services.email.roundup import unsubscribe_links, zone_for
from app.services.email.templates import moment, share_notice
from app.services.self_share import WAIT, RunningOut, running

# Photos are added one after another, and each starts the 24 hours again.
SETTLE = timedelta(minutes=15)


def wants_it(user: User, now: datetime) -> bool:
    return (
        user.notify_self_share
        and user.email_verified_at is not None
        and deletion_state(user, now) == "active"
    )


async def _queue_one(
    db: AsyncSession, user: User, shares: list[tuple[datetime, RunningOut]]
) -> None:
    first, share = min(shares, key=lambda s: s[0])
    unsubscribe_link, headers = unsubscribe_links(user.id, "share")
    rendered = share_notice(
        len(shares),
        share.people,
        moment(first.astimezone(await zone_for(db, user))),
        f"{get_settings().web_base_url.rstrip('/')}/diaries",
        unsubscribe_link,
    )
    await enqueue(
        db, user_id=user.id, to=user.email, kind=SELF_SHARE, rendered=rendered, headers=headers
    )


async def queue_notices(db: AsyncSession, now: datetime) -> int:
    """Queue what is to be told now. The caller commits; `dispatch_email` sends."""
    clocks = await db.execute(
        select(EntrySelfShare.entry_id, Entry.diary_id)
        .join(Entry, Entry.id == EntrySelfShare.entry_id)
        .where(
            EntrySelfShare.emailed_at.is_(None),
            EntrySelfShare.shares_at > now,
            EntrySelfShare.shares_at <= now + WAIT - SETTLE,
        )
        .with_for_update(of=EntrySelfShare, skip_locked=True)
    )
    due = {entry_id: diary_id for entry_id, diary_id in clocks.all()}
    if not due:
        return 0
    members = select(DiaryPermission.user_id).where(DiaryPermission.diary_id.in_(due.values()))
    owners = select(Diary.owner_user_id).where(Diary.id.in_(due.values()))
    users = await db.scalars(select(User).where(User.id.in_(members.union(owners))))
    told, queued = set(), 0
    for user in users.all():
        # What they may edit, and only what is still going out at the time the clock says.
        shares = [
            (r.shares_at, r)
            for r in await running(db, user.id)
            if r.entry_id in due and r.shares_at is not None
        ]
        told |= {r.entry_id for _, r in shares}
        if shares and wants_it(user, now):
            await _queue_one(db, user, shares)
            queued += 1
    await db.execute(
        update(EntrySelfShare).where(EntrySelfShare.entry_id.in_(told)).values(emailed_at=now)
    )
    return queued
