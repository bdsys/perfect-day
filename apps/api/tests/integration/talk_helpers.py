"""Shared set-up for the reactions, comments and bell tests (row 122)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.core.security import create_access_token
from app.models import (
    CommentReaction,
    Diary,
    DiaryPermission,
    Entry,
    EntryComment,
    EntryReaction,
    User,
)
from tests.fixtures.factories import make_diary, make_entry, make_user


def auth(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(str(user.id))}"}


def ago(**delta: float) -> datetime:
    return datetime.now(UTC) - timedelta(**delta)


async def share(db, diary: Diary, user: User, role: str = "viewer") -> None:
    db.add(DiaryPermission(diary_id=diary.id, user_id=user.id, role=role))
    await db.commit()


async def published(
    db, diary: Diary, title: str | None = "Swings at Maple Park", at: datetime | None = None
) -> Entry:
    entry = await make_entry(db, diary, title=title, status="published")
    entry.published_at = at or datetime.now(UTC)
    await db.commit()
    return entry


async def comment(
    db,
    entry: Entry,
    user: User,
    body: str = "Look how high!",
    at: datetime | None = None,
    to: EntryComment | None = None,
) -> EntryComment:
    """*to*: the comment this one is a reply to."""
    row = EntryComment(
        entry_id=entry.id,
        user_id=user.id,
        body=body,
        created_at=at or datetime.now(UTC),
        reply_to_id=to.id if to else None,
    )
    db.add(row)
    await db.commit()
    return row


async def react(
    db, entry: Entry, user: User, kind: str = "love", at: datetime | None = None
) -> EntryReaction:
    row = EntryReaction(
        entry_id=entry.id, user_id=user.id, kind=kind, reacted_at=at or datetime.now(UTC)
    )
    db.add(row)
    await db.commit()
    return row


async def react_to(
    db, said: EntryComment, user: User, kind: str = "love", at: datetime | None = None
) -> CommentReaction:
    row = CommentReaction(
        comment_id=said.id, user_id=user.id, kind=kind, reacted_at=at or datetime.now(UTC)
    )
    db.add(row)
    await db.commit()
    return row


async def make_family(db) -> SimpleNamespace:
    """Sam owns Nora's Diary (on Family); Mary and Ana are in it, Eve is not. One published
    entry. Owned for a year, so what a test dates in the past still counts."""
    owner = await make_user(db, display_name="Sam", subscription_tier="family")
    mary = await make_user(db, display_name="Mary")
    ana = await make_user(db, display_name="Ana")
    eve = await make_user(db, display_name="Eve")
    diary = await make_diary(db, owner, name="Nora's Diary")
    diary.owned_since = ago(days=365)
    await db.commit()
    await share(db, diary, mary)
    await share(db, diary, ana)
    entry = await published(db, diary)
    return SimpleNamespace(owner=owner, mary=mary, ana=ana, eve=eve, diary=diary, entry=entry)
