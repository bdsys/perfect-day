"""The hand-over at the hard delete: chosen diaries and the photos that stay behind.

Called by hard_delete_user after the row-54 check and before the owned diaries are
deleted. These are retry-safe steps, not one transaction: each one re-checks state,
objects are copied before any row points at them, and the old copies are left for
the prefix scrub at the end of hard_delete_user. Any step may fail; the next hourly
run sees what was committed and finishes the rest.

Hard deletes are single-flight (hard_delete.hard_delete_lock): a photo may be handed to
an account that is itself due for deletion, because that deletion is never running at
the same time and, when it runs, treats the photo as its own.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import structlog
from sqlalchemy import delete, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import deletion_state
from app.core.photo_crypto import unwrap_dek, wrap_dek
from app.models import (
    AuditLog,
    AutoCreationRule,
    BackfillRun,
    Diary,
    DiaryCalendarFilter,
    DiaryPermission,
    Entry,
    EntryPhoto,
    Event,
    Invitation,
    Photo,
    ScanJob,
    User,
)
from app.services.deletion_records import GOES_WITH_IT
from app.services.diary_slugs import unique_slug
from app.services.friends import make_friends
from app.services.self_share import ASK, AUTO, with_sharing
from app.services.sharing import lock_diary_sharing
from app.workers.utils import db_session

log = structlog.get_logger()

_PHOTO_KEY_ATTRS = ("s3_key", "thumbnail_s3_key", "display_s3_key")


# ---------------------------------------------------------------------------
# Diaries
# ---------------------------------------------------------------------------


async def transfer_chosen_diaries(departing_user_id: uuid.UUID) -> list[uuid.UUID]:
    """Give each diary the departing owner chose a recipient for to that recipient.

    One session per diary, so a failure leaves the diaries already moved moved.
    Returns the ids moved by this call.
    """
    async with db_session() as db:
        diary_ids = list(
            (
                await db.execute(
                    select(Diary.id).where(
                        Diary.owner_user_id == departing_user_id,
                        Diary.handover_to_user_id.is_not(None),
                    )
                )
            ).scalars()
        )
    moved: list[uuid.UUID] = []
    for diary_id in diary_ids:
        if await _transfer_one(diary_id, departing_user_id):
            moved.append(diary_id)
    return moved


async def _transfer_one(diary_id: uuid.UUID, departing_user_id: uuid.UUID) -> bool:
    async with db_session() as db:
        diary = (await db.execute(select(Diary).where(Diary.id == diary_id))).scalar_one_or_none()
        if diary is None:
            return False
        # Lock order (the same as the sharing and diary endpoints):
        #   1. the diary's advisory share lock (accept, revoke and new-link take it first);
        #   1b. the name rule (a rule check locks it, then needs the diary and event rows);
        #   2. the diary row (decline and remove_member take it before a permission row);
        #   3. the recipient's permission row;
        #   4. the recipient's user row, FOR SHARE (their own account delete waits);
        #   5. the recipient's per-user creation lock (create_diary and restore_diary
        #      take it and then touch only the recipient's own diaries, never this one).
        await lock_diary_sharing(db, diary)
        await db.execute(
            select(AutoCreationRule.id)
            .where(AutoCreationRule.diary_id == diary_id, AutoCreationRule.source == "auto_name")
            .with_for_update(key_share=True)
        )
        diary = (
            await db.execute(
                select(Diary)
                .where(Diary.id == diary_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if (
            diary is None
            or diary.owner_user_id != departing_user_id
            or diary.handover_to_user_id is None
        ):
            return False  # already handed over on an earlier run, or declined
        recipient_id = diary.handover_to_user_id

        if diary.deleted_at is not None:
            # A diary in the trash is not handed over: it goes with the account.
            return _skip(diary, "diary_deleted")
        perm = (
            await db.execute(
                select(DiaryPermission)
                .where(
                    DiaryPermission.diary_id == diary.id,
                    DiaryPermission.user_id == recipient_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if perm is None:
            return _skip(diary, "not_member")
        recipient = (
            await db.execute(
                select(User)
                .where(User.id == recipient_id)
                .with_for_update(read=True)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if recipient is None or deletion_state(recipient) != "active":
            return _skip(diary, "recipient_not_active")
        await give_diary(db, diary, recipient_id)
    log.info("handover_diary_transferred", diary_id=str(diary_id), to_user_id=str(recipient_id))
    return True


async def give_diary(db: AsyncSession, diary: Diary, recipient_id: uuid.UUID) -> None:
    """Make *recipient_id* the diary's owner. The caller holds the diary's row and has checked
    that the recipient exists. They need not be a member: a restore gives a diary back to its
    last owner, who may have joined after the night that was restored (row 67).
    """
    # A diary the recipient creates or restores at this moment can't take the slug
    # chosen below (it would fail on uq_diaries_owner_slug).
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:uid))").bindparams(uid=str(recipient_id))
    )

    # Before the owner changes: a query here autoflushes, and the new owner's
    # slugs are what must not clash (uq_diaries_owner_slug).
    slug = await unique_slug(db, recipient_id, diary.slug, exclude_diary_id=diary.id)
    diary.owner_user_id = recipient_id
    diary.owned_since = datetime.now(tz=UTC)
    diary.handover_to_user_id = None
    diary.slug = slug
    # Scanning used the old owner's Google account; the new owner turns it back on.
    diary.scan_enabled = False
    # Their access becomes ownership; nobody was taken off the diary (row 67).
    await db.execute(GOES_WITH_IT)
    await db.execute(
        delete(DiaryPermission).where(
            DiaryPermission.diary_id == diary.id, DiaryPermission.user_id == recipient_id
        )
    )
    # The people in it are the new owner's friends, as they were the old one's (row 147).
    in_it = select(DiaryPermission.user_id).where(DiaryPermission.diary_id == diary.id)
    for member_id in (await db.scalars(in_it)).all():
        await make_friends(db, recipient_id, member_id, by_itself=True)
    await db.execute(
        delete(DiaryCalendarFilter).where(DiaryCalendarFilter.diary_id == diary.id)
    )
    # Events not in any entry came from the old owner's calendar.
    await db.execute(delete(Event).where(Event.diary_id == diary.id, Event.entry_id.is_(None)))
    # The new owner connects a calendar of their own: its first scan has the name rule's
    # limit on past events, as any first scan does (workers/name_picks.py).
    await db.execute(
        update(AutoCreationRule)
        .where(AutoCreationRule.diary_id == diary.id, AutoCreationRule.source == "auto_name")
        .values(past_until=None, past_picks=None)
    )
    # Nor did they choose that entries share themselves (row 169).
    automatic = await db.scalars(
        select(AutoCreationRule).where(
            AutoCreationRule.diary_id == diary.id,
            AutoCreationRule.options["sharing"].astext == AUTO,
        )
    )
    for rule in automatic.all():
        rule.options = with_sharing(rule.options, ASK, datetime.now(tz=UTC))
    await db.execute(
        update(ScanJob)
        .where(ScanJob.diary_id == diary.id)
        .values(
            last_calendar_cursor=None,
            last_photos_cursor=None,
            next_scan_after=None,
            consecutive_failures=0,
        )
    )
    # A backfill still waiting would read the new owner's Google account, which
    # they never pointed at this diary.
    await db.execute(
        update(BackfillRun)
        .where(BackfillRun.diary_id == diary.id, BackfillRun.status == "pending")
        .values(status="cancelled", completed_at=datetime.now(tz=UTC))
    )
    await db.execute(
        delete(Invitation).where(
            Invitation.diary_id == diary.id, Invitation.accepted_at.is_(None)
        )
    )
    db.add(
        AuditLog(
            action="diary.handover",
            target_type="diary",
            target_id=diary.id,
            meta={"to_user_id": str(recipient_id)},
        )
    )


def _skip(diary: Diary, reason: str) -> bool:
    """Clear the choice; the diary is then deleted with the account, as without one."""
    diary.handover_to_user_id = None
    log.info("handover_skipped", diary_id=str(diary.id), reason=reason)
    return False


# ---------------------------------------------------------------------------
# Photos
# ---------------------------------------------------------------------------


def _earliest_target(departing_user_id: uuid.UUID):
    """(photo id, owner of the diary holding its earliest attachment outside the
    departing user's diaries), one row per photo: DISTINCT ON keeps the first entry
    by Entry.created_at, Entry.id. Soft-deleted entries and diaries count."""
    return (
        select(Photo.id, Diary.owner_user_id)
        .join(EntryPhoto, EntryPhoto.photo_id == Photo.id)
        .join(Entry, Entry.id == EntryPhoto.entry_id)
        .join(Diary, Diary.id == Entry.diary_id)
        .where(Diary.owner_user_id != departing_user_id)
        .order_by(Photo.id, Entry.created_at, Entry.id)
        .distinct(Photo.id)
    )


async def move_departing_photos(departing_user_id: uuid.UUID) -> int:
    """Move the departing user's photos that live on in other people's diaries.

    Covers every finalized, live photo of theirs attached to an entry (soft-deleted
    entries and diaries included) in a diary they don't own. Each goes to the owner of
    the diary holding its earliest attachment, by Entry.created_at, Entry.id. Run after
    transfer_chosen_diaries, so a handed-over diary already counts as not theirs.
    Returns how many photos changed owner (a Google Photos duplicate merged into the
    new owner's copy counts; a photo skipped or with its original missing does not).
    """
    async with db_session() as db:
        rows = (
            await db.execute(
                _earliest_target(departing_user_id).where(
                    Photo.user_id == departing_user_id,
                    Photo.finalized_at.is_not(None),
                    Photo.deleted_at.is_(None),
                    Photo.dek_ciphertext.is_not(None),
                )
            )
        ).all()
    moved = 0
    for photo_id, new_owner_id in rows:
        if await _move_photo(photo_id, departing_user_id, new_owner_id):
            moved += 1
    return moved


def _moved_key(key: str, departing_user_id: uuid.UUID, new_owner_id: uuid.UUID) -> str:
    prefix = f"{departing_user_id}/"
    if key.startswith(prefix):
        return f"{new_owner_id}/{key[len(prefix) :]}"
    return f"{new_owner_id}/{key.rsplit('/', 1)[-1]}"


def _is_missing_source(exc: Exception) -> bool:
    from botocore.exceptions import ClientError

    if not isinstance(exc, ClientError):
        return False
    error = exc.response.get("Error", {})
    return error.get("Code") in ("NoSuchKey", "404")


async def _move_photo(
    photo_id: uuid.UUID, departing_user_id: uuid.UUID, new_owner_id: uuid.UUID
) -> bool:
    """Give the photo to the owner of its earliest other diary. True when it moved.

    *new_owner_id* is what move_departing_photos worked out; it is worked out again
    under the photo's row lock. Any owner of a diary holding the photo will do, even
    one past its own deletion deadline: hard deletes are single-flight
    (hard_delete_lock), so that account's deletion is not running now, and when it
    runs it hands the diary on (and the photo with it) or deletes the diary (and the
    photo goes with it). Safe to run again after any failure.
    """
    from app.core.config import get_settings
    from app.core.dependencies import get_s3

    async with db_session() as db:
        photo = (
            await db.execute(
                select(Photo)
                .where(Photo.id == photo_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if photo is None or photo.user_id != departing_user_id:
            return False  # moved (or merged) on an earlier run
        if photo.dek_ciphertext is None:
            return False

        # Worked out again under the row lock, in case attachments changed since the
        # caller's query. Moving to whichever owner it names is safe only because no
        # other hard delete runs alongside this one (hard_delete_lock): that owner's
        # own deletion, if due, comes later and finds the photo as its own. Refusing a
        # past-deadline owner instead would let two co-parents, each with a photo in
        # the other's diary, block each other's deletion for good.
        target = (
            await db.execute(_earliest_target(departing_user_id).where(Photo.id == photo.id))
        ).first()
        if target is None:
            return False  # no longer in anyone else's diary: it goes with the account
        if target.owner_user_id != new_owner_id:
            log.info("handover_photo_target_changed", photo_id=str(photo_id))
            new_owner_id = target.owner_user_id

        if photo.source == "google_photos" and photo.external_id is not None:
            existing_id = (
                await db.execute(
                    select(Photo.id).where(
                        Photo.user_id == new_owner_id,
                        Photo.source == photo.source,
                        Photo.external_id == photo.external_id,
                        Photo.deleted_at.is_(None),
                    )
                )
            ).scalar_one_or_none()
            if existing_id is not None:
                # The new owner already has this Google photo: keep theirs, point every
                # link at it, and drop this row. Its objects stay for the prefix scrub.
                # Not a deletion: the new owner keeps their copy on the same entries. Written
                # down as one, a restore would take the picture off those entries (row 67).
                await db.execute(GOES_WITH_IT)
                already_linked = select(EntryPhoto.entry_id).where(
                    EntryPhoto.photo_id == existing_id
                )
                await db.execute(
                    delete(EntryPhoto)
                    .where(
                        EntryPhoto.photo_id == photo.id,
                        EntryPhoto.entry_id.in_(already_linked),
                    )
                    .execution_options(synchronize_session=False)
                )
                await db.execute(
                    update(EntryPhoto)
                    .where(EntryPhoto.photo_id == photo.id)
                    .values(photo_id=existing_id)
                    .execution_options(synchronize_session=False)
                )
                await db.execute(delete(Photo).where(Photo.id == photo.id))
                log.info(
                    "handover_photo_moved", photo_id=str(photo_id), to_user_id=str(new_owner_id)
                )
                return True

        # Copy first; a row only ever points at objects that exist. A copy left behind
        # by a run that failed before the commit is overwritten by the next one.
        settings = get_settings()
        bucket = settings.s3_bucket_photos
        s3 = get_s3()
        new_keys: dict[str, str | None] = {}
        for attr in _PHOTO_KEY_ATTRS:
            old_key = getattr(photo, attr)
            if not old_key:
                continue
            new_key = _moved_key(old_key, departing_user_id, new_owner_id)
            try:
                s3.copy_object(
                    Bucket=bucket, Key=new_key, CopySource={"Bucket": bucket, "Key": old_key}
                )
            except Exception as e:
                if _is_missing_source(e):
                    # Gone already (not a storage outage): retrying would never finish
                    # the account deletion. A missing original means the photo is
                    # unreadable, so it is not moved and goes with the account; a
                    # missing thumbnail or display copy is dropped from the row.
                    log.warning("handover_photo_source_missing", photo_id=str(photo_id), kind=attr)
                    if attr == "s3_key":
                        return False
                    new_keys[attr] = None
                    continue
                log.warning(
                    "handover_photo_move_failed", photo_id=str(photo_id), error=type(e).__name__
                )
                raise
            new_keys[attr] = new_key

        photo.dek_ciphertext = wrap_dek(
            unwrap_dek(photo.dek_ciphertext, departing_user_id), new_owner_id
        )
        for attr, key in new_keys.items():
            setattr(photo, attr, key)
        photo.user_id = new_owner_id
        # Made for the old account only, and the new owner didn't upload this file.
        photo.fingerprint = None
    log.info("handover_photo_moved", photo_id=str(photo_id), to_user_id=str(new_owner_id))
    return True
