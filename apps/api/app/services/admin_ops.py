"""The admin logic admin.sh (scripts/manage.py) and the admin panel share (tracker row 62).

Sync, on a SQLAlchemy Session: the CLI and its tests are sync, and the panel runs these
in plain `def` routes. Nothing here commits unless its docstring says so; the caller does.
Hard deletes still run the app's own async code (app/workers/hard_delete.py) through
run_hard_delete, so stored photos, the avatar and Google access go too.
"""

from __future__ import annotations

import asyncio
import re
import threading
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import delete, exists, func, select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models import Diary, Entry, EntryPhoto, OAuthToken, Photo, ScanJob, User, UserAvatar
from app.services.deletion_records import GOES_WITH_IT


class AdminOpsError(Exception):
    """A refusal; str() is the message admin.sh has always printed."""


# Exactly the accounts scripts/smoke-test.sh registers: smoke+<unix time>@example.com
# and smoke2+<unix time>@example.com. example.com is reserved (RFC 2606) and can't
# receive mail, so no real person owns one of these addresses.
SMOKE_EMAIL = re.compile(r"smoke2?\+[0-9]+@example\.com")


@dataclass(frozen=True)
class DeleteSummary:
    diaries: int
    entries: int
    photos: int


# ---------------------------------------------------------------------------
# Lookups
# ---------------------------------------------------------------------------


def find_user(db: Session, email: str) -> User:
    user = db.scalars(select(User).where(User.email == email)).first()
    if user is None:
        raise AdminOpsError(f"No user found with email {email!r}.")
    return user


def find_user_by_id(db: Session, user_id: uuid.UUID) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise AdminOpsError(f"No user found with id {str(user_id)!r}.")
    return user


def find_diary(db: Session, diary_id: uuid.UUID) -> Diary:
    diary = db.get(Diary, diary_id)
    if diary is None:
        raise AdminOpsError(f"No diary found with id {str(diary_id)!r}.")
    return diary


def find_entry(db: Session, entry_id: uuid.UUID) -> Entry:
    entry = db.get(Entry, entry_id)
    if entry is None:
        raise AdminOpsError(f"No entry found with id {str(entry_id)!r}.")
    return entry


def user_summary(db: Session, user: User) -> DeleteSummary:
    diaries = db.scalar(
        select(func.count()).select_from(Diary).where(
            Diary.owner_user_id == user.id, Diary.deleted_at.is_(None)
        )
    )
    entries = db.scalar(
        select(func.count())
        .select_from(Entry)
        .join(Diary, Entry.diary_id == Diary.id)
        .where(Diary.owner_user_id == user.id, Entry.deleted_at.is_(None))
    )
    photos = db.scalar(
        select(func.count()).select_from(Photo).where(
            Photo.user_id == user.id, Photo.deleted_at.is_(None)
        )
    )
    return DeleteSummary(diaries or 0, entries or 0, photos or 0)


def diary_summary(db: Session, diary: Diary) -> DeleteSummary:
    entries = db.scalar(
        select(func.count()).select_from(Entry).where(
            Entry.diary_id == diary.id, Entry.deleted_at.is_(None)
        )
    )
    photos = db.scalar(
        select(func.count(func.distinct(EntryPhoto.photo_id)))
        .join(Entry, EntryPhoto.entry_id == Entry.id)
        .where(Entry.diary_id == diary.id)
    )
    return DeleteSummary(1, entries or 0, photos or 0)


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------


def create_user(
    db: Session, *, email: str, password: str, tier: str, is_admin: bool = False
) -> User:
    from datetime import UTC

    if db.scalars(select(User).where(User.email == email)).first() is not None:
        raise AdminOpsError(f"User with email {email!r} already exists.")
    user = User(
        id=uuid.uuid4(),
        email=email,
        password_hash=hash_password(password),
        subscription_tier=tier,
        is_admin=is_admin,
        email_verified_at=datetime.now(UTC),
    )
    db.add(user)
    db.flush()
    return user


def set_tier(db: Session, user: User, tier: str) -> str:
    old = user.subscription_tier
    user.subscription_tier = tier
    db.flush()
    return old


# As long as an account its owner deletes (routers/v1/auth.py).
ERASED_AFTER = timedelta(days=7)


def soft_delete_user(db: Session, user: User, now: datetime) -> None:
    """Marks the user, every diary they own and those diaries' entries deleted, and has the
    hourly job erase them after ERASED_AFTER (row 142). Their owner can't undo this one."""
    # The lock the owner's own deletion and restore take: whichever comes first counts.
    locked = db.scalar(
        select(User)
        .where(User.id == user.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise AdminOpsError("This account no longer exists.")
    if user.deleted_at is not None:
        when = user.hard_delete_after
        raise AdminOpsError(
            "This account is already deleted. "
            + (
                f"It is erased on {when:%Y-%m-%d}."
                if when
                else "It has no date to be erased on: it stays until you delete it for good."
            )
        )
    user.deleted_at = now
    user.hard_delete_after = now + ERASED_AFTER
    user.deleted_by_admin = True
    diary_ids = list(db.scalars(select(Diary.id).where(Diary.owner_user_id == user.id)))
    db.query(Diary).filter(Diary.owner_user_id == user.id).update({"deleted_at": now})
    if diary_ids:
        db.query(Entry).filter(Entry.diary_id.in_(diary_ids)).update({"deleted_at": now})
    db.flush()


def mark_user_for_hard_delete(db: Session, user: User, now: datetime) -> uuid.UUID:
    """Due now, as the app's own deletion leaves it, so the hourly job finishes the
    delete if storage fails part-way."""
    user.deleted_at = user.deleted_at or now
    user.hard_delete_after = now
    db.flush()
    return user.id


# ---------------------------------------------------------------------------
# Diaries
# ---------------------------------------------------------------------------


def _slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "diary"


def create_diary(db: Session, user: User, name: str, tz: str) -> Diary:
    slug = _slugify(name)
    taken = db.scalars(
        select(Diary).where(Diary.owner_user_id == user.id, Diary.slug == slug)
    ).first()
    if taken is not None:
        slug = f"{slug}-{uuid.uuid4().hex[:6]}"
    diary = Diary(id=uuid.uuid4(), owner_user_id=user.id, name=name, slug=slug, timezone=tz)
    db.add(diary)
    db.flush()
    # Match API behaviour: every diary needs a 1:1 scan_job.
    db.add(ScanJob(diary_id=diary.id))
    db.flush()
    return diary


def soft_delete_diary(db: Session, diary: Diary, now: datetime) -> None:
    diary.deleted_at = now
    db.query(Entry).filter(Entry.diary_id == diary.id).update({"deleted_at": now})
    db.flush()


def mark_diary_for_hard_delete(db: Session, diary: Diary, now: datetime) -> uuid.UUID:
    diary.deleted_at = diary.deleted_at or now
    diary.hard_delete_after = now
    db.query(Entry).filter(Entry.diary_id == diary.id, Entry.deleted_at.is_(None)).update(
        {"deleted_at": now}
    )
    db.flush()
    return diary.id


# ---------------------------------------------------------------------------
# Entries
# ---------------------------------------------------------------------------


def create_entry(
    db: Session, diary: Diary, entry_date: date, title: str | None, body: str | None
) -> Entry:
    entry = Entry(
        id=uuid.uuid4(),
        diary_id=diary.id,
        entry_date=entry_date,
        title=title,
        body_markdown=body,
        status="draft",
        created_by="manual",
        body_source="fallback",
    )
    db.add(entry)
    db.flush()
    return entry


def soft_delete_entry(db: Session, entry: Entry, now: datetime) -> None:
    entry.deleted_at = now
    db.flush()


def hard_delete_entry(db: Session, entry: Entry) -> None:
    """Deletes the row; database foreign keys cascade, as admin.sh always has."""
    db.delete(entry)
    db.flush()


# ---------------------------------------------------------------------------
# Smoke-test accounts
# ---------------------------------------------------------------------------


def purge_smoke(db: Session) -> tuple[int, list[uuid.UUID]]:
    """Removes every smoke-test account. Commits.

    An account with no photo, avatar (in use or kept, row 94) or Google token is deleted
    directly (the database cascades), which keeps the deploy's unattended purge fast. Any
    other is marked due and its id returned: the caller runs the app's full hard delete
    for it, so stored photos and Google access never outlive the row.
    """
    from datetime import UTC

    rows = db.execute(
        select(
            User.id,
            User.email,
            User.avatar_s3_key,
            exists().where(Photo.user_id == User.id).label("has_photo"),
            exists().where(OAuthToken.user_id == User.id).label("has_token"),
            exists().where(UserAvatar.user_id == User.id).label("has_kept"),
        ).where(User.email.like("smoke%@example.com"), User.is_admin.is_(False))
    ).all()
    plain: list[uuid.UUID] = []
    full: list[uuid.UUID] = []
    for uid, email, avatar, has_photo, has_token, has_kept in rows:
        if not SMOKE_EMAIL.fullmatch(email):
            continue
        (full if (avatar or has_photo or has_token or has_kept) else plain).append(uid)
    if plain:
        db.execute(GOES_WITH_IT)
        db.execute(delete(User).where(User.id.in_(plain)))
    now = datetime.now(UTC)
    for uid in full:
        mark_user_for_hard_delete(db, find_user_by_id(db, uid), now)
    db.commit()
    return len(plain) + len(full), full


# ---------------------------------------------------------------------------
# Running the app's async hard delete from sync code
# ---------------------------------------------------------------------------

_hard_delete_guard = threading.Lock()


def run_hard_delete(run: Callable[[], Awaitable[None]]) -> None:
    """Runs the app's own hard delete to the end in a fresh event loop.

    The app's engine and Redis clients are made per loop, so both are closed after.
    One at a time per process: the panel serves requests from a thread pool, and two
    loops must never share the engine global. Re-raises whatever the delete raised.
    """
    from app.core.database import dispose_engine
    from app.core.dependencies import close_redis_for_current_loop

    async def main() -> None:
        try:
            await run()
        finally:
            try:
                await close_redis_for_current_loop()
            finally:
                await dispose_engine()

    with _hard_delete_guard:
        asyncio.run(main())
