"""Reviewing a diary's waiting drafts: what a draft says now, and who would see it."""

from __future__ import annotations

import hashlib
import json

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Diary, DiaryPermission, Entry, Invitation, User


def review_version(entry: Entry) -> str:
    """A fingerprint of what someone reads before publishing *entry*.

    Publish compares it, so a draft that changed since it was read isn't published. The
    place and the weather are left out: the worker fills them in by itself shortly after a
    draft is made. Who is tagged counts: publishing opens the entry to them. `entry_photos`,
    their photos and `tag_rows` must be loaded.
    """
    photo_ids = sorted(
        str(ep.photo_id)
        for ep in entry.entry_photos
        if ep.photo is not None and ep.photo.deleted_at is None
    )
    shown = [
        entry.title or "",
        entry.body_markdown or "",
        entry.entry_date.isoformat(),
        entry.entry_end_date.isoformat() if entry.entry_end_date else "",
        entry.flagged_tokens or [],
        entry.suggested_title or "",
        entry.suggested_body_markdown or "",
        photo_ids,
        sorted(str(t.user_id) for t in entry.tag_rows),
    ]
    return hashlib.sha256(json.dumps(shown).encode()).hexdigest()


class AudienceOut(BaseModel):
    """Who will see an entry of the diary, the caller left out."""

    people: int
    # The owner only: the display names among them, never an email address.
    names: list[str] = []
    # The owner only: invited, and not in yet.
    invited: int = 0


async def audience(db: AsyncSession, diary: Diary, caller: User) -> AudienceOut:
    """Names for the owner, a number for an editor: only the owner manages who is in a diary."""
    member_names = (
        await db.execute(
            select(User.display_name)
            .join(DiaryPermission, DiaryPermission.user_id == User.id)
            .where(DiaryPermission.diary_id == diary.id)
        )
    ).scalars()
    names = [(name or "").strip() for name in member_names]
    if caller.id != diary.owner_user_id:
        # The members without the caller, plus the owner.
        return AudienceOut(people=len(names))
    invited = await db.scalar(
        select(func.count())
        .select_from(Invitation)
        .where(
            Invitation.diary_id == diary.id,
            Invitation.accepted_at.is_(None),
            Invitation.expires_at > func.now(),
        )
    )
    return AudienceOut(
        people=len(names), names=sorted(filter(None, names), key=str.lower), invited=invited or 0
    )
