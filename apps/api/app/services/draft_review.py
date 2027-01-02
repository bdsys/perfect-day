"""Reviewing a diary's waiting drafts: what a draft says now, who would see it, and how it
stops being one."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import (
    Diary,
    DiaryPermission,
    Entry,
    EntryPhoto,
    EntryRuleMatch,
    Invitation,
    User,
)

# Everything `_entry_out_from_orm` (routers/v1/entries.py), `review_version` and
# `self_share.states` read.
ENTRY_LOADS = (
    selectinload(Entry.events),
    selectinload(Entry.rule_matches).selectinload(EntryRuleMatch.rule),
    selectinload(Entry.llm_generations),
    selectinload(Entry.entry_photos).selectinload(EntryPhoto.photo),
    selectinload(Entry.enrichments),
    selectinload(Entry.tag_rows),
)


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


def clear_suggestion(entry: Entry) -> None:
    entry.suggested_title = None
    entry.suggested_body_markdown = None
    entry.suggested_flagged_tokens = None
    entry.suggested_body_source = None
    entry.suggested_at = None


def finish_draft(entry: Entry, status: str, by: uuid.UUID | None, now: datetime) -> None:
    """Make a draft an entry for everyone, or just for us. The caller holds the entry's row.
    *by*: who pressed Publish; None when it shared itself (services/self_share.py)."""
    entry.status = status
    entry.published_at = now
    entry.published_by_user_id = by
    # Publishing is the parent's sign-off: warnings and any pending suggestion go.
    entry.flagged_tokens = []
    clear_suggestion(entry)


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
