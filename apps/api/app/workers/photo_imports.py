"""Copy a parent's Google Photos picks into their library and onto an entry (item 14), or only
into the library when picked on the Photos page (row 110).

Runs inside the ``process_photo_import`` Celery task, so it finishes even when
the parent's phone tab has closed. One run either polls the picker session
once (and asks to be run again after Google's poll interval) or copies every
picked item, one at a time, committing after each.

Privacy: logs carry the import id and counts only, never tokens, base URLs,
file names or bytes.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import cast

import structlog
from sqlalchemy import CursorResult, and_, func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.models import (
    Diary,
    DiaryPermission,
    Entry,
    EntryPhoto,
    OAuthToken,
    Photo,
    PhotoImport,
    User,
)
from app.services import google_photos
from app.services.google_photos import (
    GoogleAuthError,
    GoogleError,
    GoogleUnavailable,
    PickedItem,
)
from app.services.photo_limits import photo_room
from app.services.read_only import is_diary_read_only
from app.services.sharing import effective_role
from app.services.storage import counts_toward, ensure_storage_room

log = structlog.get_logger()

MIN_POLL_S = 1.0
MAX_POLL_S = 60.0
LIST_RETRIES = 3  # Ruling P1: retries after the first try, then "failed"
ACTIVE = ("waiting", "copying")
WAITING_GRACE = timedelta(minutes=5)  # past expires_at, the worker's own expiry gets first go
COPYING_IDLE = timedelta(minutes=30)  # no per-item commit for this long: the chain died
BUSY_RETRY_S = 60.0  # another run is copying this import: look again, in case it dies


@dataclass(frozen=True)
class Requeue:
    """Run the import again after *countdown* seconds."""

    countdown: float
    list_attempt: int = 0
    poll_s: float | None = None  # Google's poll interval, carried between runs


@dataclass(frozen=True)
class _CopyNow:
    """This run claimed the finished pick ("copying") and must copy it now."""

    poll_s: float | None


def poll_countdown(seconds: float | None) -> float:
    """Google's poll interval, kept within sane bounds."""
    if seconds is None:
        return google_photos.DEFAULT_POLL_S
    return min(max(seconds, MIN_POLL_S), MAX_POLL_S)


async def access_token_for(db: AsyncSession, user_id: uuid.UUID) -> str:
    """A fresh access token for the user's Google Photos connection.

    Raises GoogleAuthError when the parent must reconnect (no connection, no
    picker scope, revoked, refresh refused for good) and GoogleUnavailable when
    a refresh failed for a reason that may pass.
    """
    from app.routers.v1.integrations import PHOTOS_SHORT
    from app.workers.token_refresh import ensure_fresh_access_token

    row = (
        await db.execute(
            select(OAuthToken).where(OAuthToken.user_id == user_id, OAuthToken.provider == "google")
        )
    ).scalar_one_or_none()
    if row is None or row.revoked_at is not None or PHOTOS_SHORT not in (row.scopes_granted or []):
        raise GoogleAuthError("photos not connected")
    token = await ensure_fresh_access_token(row, db)
    if token:
        return token
    await db.commit()  # keep a revoked_at set by an invalid_grant refresh
    if row.revoked_at is not None or not row.refresh_token_ciphertext:
        raise GoogleAuthError("token refresh refused")
    raise GoogleUnavailable("token refresh failed")


async def delete_session_quietly(db: AsyncSession, imp: PhotoImport) -> None:
    """Best effort: the session expires at Google anyway."""
    try:
        token = await access_token_for(db, imp.user_id)
        await google_photos.GooglePhotosClient(token).delete_session(imp.google_session_id)
    except Exception as exc:  # noqa: BLE001 — never fail an import over clean-up
        log.info(
            "photo_import_session_delete_failed", import_id=str(imp.id), error=type(exc).__name__
        )


@asynccontextmanager
async def _only_copier(db: AsyncSession, import_id: uuid.UUID) -> AsyncIterator[bool]:
    """True while this run is the only one copying the import; False if another one is.

    The broker can deliver a task twice, and both runs would download and count every pick.
    The lock belongs to a database connection kept open for the whole copy (the session's
    own changes at every commit), so a worker that dies lets go of it at once and the
    re-delivered task resumes the copy.
    """
    key = func.hashtextextended(f"photo_import:{import_id}", 0)
    async with cast(AsyncEngine, db.bind).connect() as conn:
        # No open transaction for the minutes a copy can take.
        await conn.execution_options(isolation_level="AUTOCOMMIT")
        mine = bool(await conn.scalar(select(func.pg_try_advisory_lock(key))))
        try:
            yield mine
        finally:
            if mine:
                try:
                    await conn.execute(select(func.pg_advisory_unlock(key)))
                except Exception:  # noqa: BLE001 — closing the connection lets go of it too
                    await conn.invalidate()


async def _load(db: AsyncSession, import_id: uuid.UUID) -> PhotoImport | None:
    return (
        await db.execute(
            select(PhotoImport)
            .where(PhotoImport.id == import_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def _set_status(
    db: AsyncSession,
    imp: PhotoImport,
    status: str,
    *,
    only_from: tuple[str, ...] = ACTIVE,
) -> bool:
    """End (or move) the import, but only from *only_from*; True if this call changed it.

    A guarded UPDATE, so a cancel or a sweep that got there first is never
    overwritten. *imp* is refreshed either way, so after a no-op it shows what
    the database holds and the caller can see it did not win.
    """
    result = await db.execute(
        update(PhotoImport)
        .where(PhotoImport.id == imp.id, PhotoImport.status.in_(only_from))
        .values(status=status)
    )
    await db.commit()
    await db.refresh(imp)
    changed = cast(CursorResult, result).rowcount == 1
    if changed:
        log.info(
            "photo_import_finished",
            import_id=str(imp.id),
            status=status,
            added=imp.added_count,
            already_there=imp.already_there,
            skipped_videos=imp.skipped_videos,
            over_limit=imp.over_limit,
            failed=len(imp.failed_names or []),
        )
    return changed


async def mark_failed(import_id: uuid.UUID) -> None:
    """Used when the import can't be queued again: it would otherwise wait forever."""
    from app.workers.utils import db_session

    async with db_session() as db:
        imp = await _load(db, import_id)
        if imp is not None and imp.status in ACTIVE:
            await _set_status(db, imp, "failed")


async def run_photo_import(
    import_id: uuid.UUID, *, list_attempt: int = 0, poll_s: float | None = None
) -> Requeue | None:
    """Do one step of the import. Returns a Requeue when it must run again.

    *poll_s* is the poll interval Google gave last; outage retries wait that long.
    """
    from app.workers.utils import db_session

    async with db_session() as db:
        imp = await _load(db, import_id)
        if imp is None:
            return None
        if imp.status in ("cancelled", "expired"):  # ended by the person, or by a newer pick
            await delete_session_quietly(db, imp)
            return None
        if imp.status not in ACTIVE:
            return None
        try:
            if imp.status == "waiting":
                step = await _poll(db, imp, poll_s)
                if not isinstance(step, _CopyNow):
                    return step
                poll_s = step.poll_s
            async with _only_copier(db, import_id) as mine:
                if not mine:
                    log.info("photo_import_already_copying", import_id=str(import_id))
                    return Requeue(BUSY_RETRY_S, list_attempt, poll_s)
                # The other run may have ended the import between the load and the lock.
                imp = await _load(db, import_id)
                if imp is None or imp.status != "copying":
                    if imp is not None and imp.status == "cancelled":
                        await delete_session_quietly(db, imp)
                    return None
                return await _copy(db, imp, list_attempt, poll_s)
        except GoogleAuthError:
            await db.rollback()
            imp = await _load(db, import_id)
            if imp is not None and imp.status in ACTIVE:
                await _set_status(db, imp, "needs_reconnect")
            return None


async def _poll(
    db: AsyncSession, imp: PhotoImport, poll_s: float | None
) -> Requeue | _CopyNow | None:
    """Check the picker session once; None when the import has ended."""
    if imp.expires_at is not None and datetime.now(tz=UTC) >= imp.expires_at:
        await _set_status(db, imp, "expired")
        await delete_session_quietly(db, imp)
        return None
    try:
        token = await access_token_for(db, imp.user_id)
        session = await google_photos.GooglePhotosClient(token).get_session(imp.google_session_id)
    except GoogleUnavailable:
        # Ruling P1: try again at the next poll, until expires_at.
        log.info("photo_import_poll_unavailable", import_id=str(imp.id))
        return Requeue(poll_countdown(poll_s), poll_s=poll_s)
    except GoogleAuthError:
        raise
    except GoogleError:
        await _set_status(db, imp, "failed")
        return None
    if not session.items_set:
        return Requeue(poll_countdown(session.poll_interval_s), poll_s=session.poll_interval_s)

    # Claim the copy; a cancel (or another run) that got there first wins.
    claimed = await db.execute(
        update(PhotoImport)
        .where(PhotoImport.id == imp.id, PhotoImport.status == "waiting")
        .values(status="copying")
    )
    await db.commit()
    await db.refresh(imp)
    if cast(CursorResult, claimed).rowcount == 1:
        return _CopyNow(session.poll_interval_s)
    if imp.status in ("cancelled", "expired"):
        await delete_session_quietly(db, imp)
    return None


async def _copy(
    db: AsyncSession, imp: PhotoImport, list_attempt: int, poll_s: float | None
) -> Requeue | None:
    from fastapi import HTTPException

    from app.routers.v1.entries import _get_entry_or_404
    from app.services.photo_ingest import ingest_photo, photo_zone
    from app.workers.tasks import queue_location_refresh

    entry_id = imp.entry_id  # None: into the library only, onto no entry (row 110)
    user = await db.get(User, imp.user_id)
    if user is None:
        await _set_status(db, imp, "failed")
        await delete_session_quietly(db, imp)
        return None
    if entry_id is not None:
        try:
            # The picker may have been open for a while: the parent must still edit the entry.
            await _get_entry_or_404(entry_id, user, db, require_editor=True)
        except HTTPException:
            await _set_status(db, imp, "failed")
            await delete_session_quietly(db, imp)
            return None

    try:
        token = await access_token_for(db, imp.user_id)
        items = await google_photos.GooglePhotosClient(token).list_items(imp.google_session_id)
    except GoogleUnavailable:
        if list_attempt < LIST_RETRIES:
            log.info("photo_import_list_unavailable", import_id=str(imp.id), attempt=list_attempt)
            return Requeue(poll_countdown(poll_s), list_attempt + 1, poll_s)
        await _set_status(db, imp, "failed")
        return None
    except GoogleAuthError:
        raise
    except GoogleError:
        await _set_status(db, imp, "failed")
        return None

    # A pass copies every item; a re-delivered task starts the pass again, so
    # per-pass counts restart. Items already attached to an entry are not counted
    # twice (_attach says so). A library import counts every pick in the pass, so
    # its count restarts with the pass too (row 110 review).
    #
    # Row 113: picks already on the entry are counted apart. A re-delivered pass finds
    # this import's own earlier links on the entry too, so already_there is never counted
    # directly: it is the picks found on the entry in this pass (new links and existing
    # ones) less everything this import attached (added_count, kept across passes). That
    # can undercount on a pass that stops early, never overcount.
    #
    # Row 116: once the plan's photo limit fills the entry, the rest of the pick is
    # still sorted (videos, already there, or over_limit) but nothing more is
    # downloaded, so the notice can say how many the limit left out.
    imp.already_there = 0
    on_entry = 0
    imp.skipped_videos = 0
    imp.over_limit = 0
    imp.over_storage = 0
    imp.failed_names = []
    if entry_id is None:
        imp.added_count = 0
    await db.commit()

    added_any = False
    full = False  # row 116: the plan's photo limit has filled the entry
    storage_full = False  # a photo did not fit in the plan's storage: download no more
    payer = user if entry_id is None else await _diary_owner(db, entry_id) or user
    zone = await photo_zone(db, imp.user_id, await _diary_timezone(db, entry_id))
    try:
        for item in items:
            await db.refresh(imp, ["status"])
            if imp.status != "copying":  # cancelled meanwhile
                break
            if item.type == "VIDEO":
                imp.skipped_videos += 1
                await db.commit()
                continue
            try:
                photo = await _library_photo(db, imp.user_id, item.id)
                if (
                    entry_id is not None
                    and photo is not None
                    and await _on_entry(db, entry_id, photo.id)
                ):
                    # Already there (row 113): nothing to add, so the plan's limit has
                    # nothing to say about it either; count it before the full check.
                    on_entry += 1
                    imp.already_there = max(0, on_entry - imp.added_count)
                    await db.commit()
                    continue
                if full or (entry_id is not None and await _entry_is_full(db, entry_id)):
                    # The plan's photo limit: download nothing more, count the rest.
                    full = True
                    imp.over_limit += 1
                    await db.commit()
                    continue
                if photo is None:
                    if storage_full:
                        imp.over_storage += 1
                        await db.commit()
                        continue
                    token = await access_token_for(db, imp.user_id)
                    data = await google_photos.GooglePhotosClient(token).download(item)
                    try:
                        photo = await ingest_photo(
                            db,
                            owner=user,
                            data=data,
                            source="google_photos",
                            storage_of=payer,
                            external_id=item.id,
                            taken_at_fallback=item.create_time,
                            zone=zone,
                        )
                    except HTTPException:  # only the storage check raises one
                        storage_full = True
                        imp.over_storage += 1
                        await db.commit()
                        continue
                    del data
                    # Lets the account go before the entry is locked below (app/services/
                    # storage.py has the order). A pass that starts again finds the photo.
                    await db.commit()
                if entry_id is None:
                    # Into the library only. A pick already there counts too: it is in the
                    # library, which is what was asked (and "none picked" would be wrong).
                    imp.added_count += 1
                    await db.commit()
                    continue
                # Rights can be taken away while the copy runs (a download takes up to a
                # minute): check once per item, right before attaching. The photo just
                # downloaded stays in the library; earlier photos stay attached.
                if not await _can_still_edit(db, entry_id, imp.user_id):
                    await _set_status(db, imp, "failed")
                    break
                # Locks the entry row until the commit below, so a concurrent attach
                # cannot take the last place between this check and the link.
                if await _entry_is_full(db, entry_id, lock=True):
                    # Filled while this photo downloaded: it stays in the library only.
                    full = True
                    imp.over_limit += 1
                    await db.commit()  # also releases the entry row's lock
                    continue
                if not await counts_toward(db, photo.id, payer.id):
                    try:
                        await ensure_storage_room(db, payer, photo.bytes or 0)
                    except HTTPException:
                        imp.over_storage += 1
                        await db.commit()
                        continue
                if await _attach(db, entry_id, photo.id, imp.user_id):
                    imp.added_count += 1
                    added_any = True
                on_entry += 1
                imp.already_there = max(0, on_entry - imp.added_count)
                await db.commit()
            except GoogleAuthError:
                raise
            except Exception as exc:  # noqa: BLE001 — one bad item must not stop the rest
                await db.rollback()  # expires everything loaded: reload what the loop uses
                await db.refresh(imp)
                await db.refresh(user)
                await db.refresh(payer)
                imp.failed_names = [*(imp.failed_names or []), _name(item)]
                await db.commit()
                log.warning(
                    "photo_import_item_failed", import_id=str(imp.id), error=type(exc).__name__
                )
        else:
            await _set_status(db, imp, "done")  # no-op if a cancel or the sweep got there first
        # Every way out has ended the import (done, cancelled, swept or failed): the
        # Google session is not needed any more.
        await delete_session_quietly(db, imp)
    finally:
        if added_any and entry_id is not None:
            queue_location_refresh(entry_id)
    return None


async def _entry_is_full(db: AsyncSession, entry_id: uuid.UUID, *, lock: bool = False) -> bool:
    """True when the diary owner's plan leaves the entry no room for another photo."""
    owner = await _diary_owner(db, entry_id)
    if owner is None:
        return False
    return await photo_room(db, entry_id, owner, lock=lock) == 0


async def _diary_timezone(db: AsyncSession, entry_id: uuid.UUID | None) -> str | None:
    if entry_id is None:  # into the library only
        return None
    return await db.scalar(
        select(Diary.timezone)
        .join(Entry, Entry.diary_id == Diary.id)
        .where(Entry.id == entry_id)
    )


async def _diary_owner(db: AsyncSession, entry_id: uuid.UUID) -> User | None:
    """The owner of the entry's diary, as it is now."""
    owner_id = (
        await db.execute(
            select(Diary.owner_user_id)
            .join(Entry, Entry.diary_id == Diary.id)
            .where(Entry.id == entry_id)
        )
    ).scalar_one_or_none()
    return await db.get(User, owner_id, populate_existing=True) if owner_id is not None else None


async def _can_still_edit(db: AsyncSession, entry_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """One scalar query mirroring _get_entry_or_404(require_editor=True).

    The entry and its diary are not deleted and the user owns the diary or holds an
    editor permission that counts (effective_role: the owner is on Family). Scalars, not ORM objects, so a role changed
    since an earlier load is never served from the identity map. A diary over its
    owner's plan limit is read-only, so nobody can edit it.
    """
    row = (
        await db.execute(
            select(Diary.id, Diary.owner_user_id, DiaryPermission.role, User.subscription_tier)
            .select_from(Entry)
            .join(Diary, Diary.id == Entry.diary_id)
            .join(User, User.id == Diary.owner_user_id)
            .outerjoin(
                DiaryPermission,
                and_(DiaryPermission.diary_id == Diary.id, DiaryPermission.user_id == user_id),
            )
            .where(Entry.id == entry_id, Entry.deleted_at.is_(None), Diary.deleted_at.is_(None))
        )
    ).first()
    if row is None:
        return False
    diary_id, owner_id, role, owner_tier = row
    # An editor whose owner is off Family acts as a viewer (effective_role).
    if not (
        owner_id == user_id
        or (role is not None and effective_role(role, owner_tier or "free") != "viewer")
    ):
        return False
    diary = await db.get(Diary, diary_id)
    if diary is not None and await is_diary_read_only(db, diary):
        log.info("diary_read_only_skip", diary_id=str(diary_id), where="photo_import")
        return False
    return True


def _name(item: PickedItem) -> str:
    return item.filename or item.id


async def _library_photo(db: AsyncSession, user_id: uuid.UUID, item_id: str) -> Photo | None:
    """The user's own earlier copy of this Google item, if they still have it."""
    return (
        await db.execute(
            select(Photo).where(
                Photo.user_id == user_id,
                Photo.source == "google_photos",
                Photo.external_id == item_id,
                Photo.deleted_at.is_(None),
                Photo.finalized_at.is_not(None),
            )
        )
    ).scalar_one_or_none()


async def _on_entry(db: AsyncSession, entry_id: uuid.UUID, photo_id: uuid.UUID) -> bool:
    """True when the photo is already linked to the entry."""
    return (
        await db.execute(
            select(EntryPhoto.photo_id).where(
                EntryPhoto.entry_id == entry_id, EntryPhoto.photo_id == photo_id
            )
        )
    ).first() is not None


async def _attach(
    db: AsyncSession, entry_id: uuid.UUID, photo_id: uuid.UUID, added_by: uuid.UUID
) -> bool:
    """Link the photo to the entry; False if it was already there."""
    existing = (
        await db.execute(
            select(EntryPhoto).where(
                EntryPhoto.entry_id == entry_id, EntryPhoto.photo_id == photo_id
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return False
    db.add(EntryPhoto(entry_id=entry_id, photo_id=photo_id, added_by_user_id=added_by))
    await db.flush()
    return True


async def sweep_stuck_imports() -> int:
    """End imports whose worker chain died, so the parent is never stuck on one.

    A ``waiting`` import long past its expiry becomes ``expired``; a ``copying``
    import with no progress (updated_at bumps on every per-item commit) becomes
    ``failed``. Each is a guarded UPDATE, so a status a live worker just set is
    never overwritten. No network calls; logs carry counts only. Returns how
    many imports were ended.
    """
    from app.workers.utils import db_session

    now = datetime.now(tz=UTC)
    async with db_session() as db:
        expired = await db.execute(
            update(PhotoImport)
            .where(
                PhotoImport.status == "waiting",
                PhotoImport.expires_at.is_not(None),
                PhotoImport.expires_at < now - WAITING_GRACE,
            )
            .values(status="expired")
        )
        failed = await db.execute(
            update(PhotoImport)
            .where(
                and_(PhotoImport.status == "copying", PhotoImport.updated_at < now - COPYING_IDLE)
            )
            .values(status="failed")
        )
        await db.commit()
    n_expired = cast(CursorResult, expired).rowcount
    n_failed = cast(CursorResult, failed).rowcount
    log.info("photo_import_sweep", expired=n_expired, failed=n_failed)
    return n_expired + n_failed
