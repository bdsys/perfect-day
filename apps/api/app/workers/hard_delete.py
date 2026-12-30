"""Hard delete cascade logic for diaries and users."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import structlog

from app.services.deletion_records import GOES_WITH_IT
from app.workers.utils import db_session

log = structlog.get_logger()

# Two-key form, so it can never collide with the one-key advisory locks taken elsewhere
# (the per-user creation lock and the per-diary sharing lock): Postgres keeps the two
# key spaces apart.
_RUN_LOCK_KEYS = "hashtext('hard_delete_pass'), 0"


@asynccontextmanager
async def hard_delete_lock(*, wait: bool) -> AsyncIterator[bool]:
    """Single-flight for hard deletes: yields True while this caller holds the lock.

    Two deletions running side by side can lose a photo: one moves it to an account
    the other is deleting at that moment (workers/handover.py). The lock is
    session-level and held on its own connection for the whole pass, so it lasts as
    long as the work, and Postgres drops it if the worker dies. With wait=False a
    caller that finds it held gets False and should skip.
    """
    from sqlalchemy import text

    from app.core.database import get_engine

    conn = await get_engine().connect()
    held = False
    try:
        if wait:
            await conn.execute(text(f"SELECT pg_advisory_lock({_RUN_LOCK_KEYS})"))
            held = True
        else:
            held = bool(
                (
                    await conn.execute(text(f"SELECT pg_try_advisory_lock({_RUN_LOCK_KEYS})"))
                ).scalar_one()
            )
        await conn.commit()  # the lock outlives the transaction; don't sit idle in one
        yield held
    finally:
        try:
            if held:
                await conn.execute(text(f"SELECT pg_advisory_unlock({_RUN_LOCK_KEYS})"))
                await conn.commit()
            await conn.close()
        except Exception as e:
            # Never hand a connection still holding the lock back to the pool:
            # dropping it ends the session, and Postgres releases the lock with it.
            log.warning("hard_delete_lock_release_failed", error=type(e).__name__)
            await conn.invalidate()
            await conn.close()


async def hard_delete_user_now(user_id: uuid.UUID) -> None:
    """hard_delete_user for the admin CLI: waits for any running pass first."""
    async with hard_delete_lock(wait=True):
        await hard_delete_user(user_id)


def _scrub_prefix(prefix: str, *, diary_id: uuid.UUID) -> None:
    """Delete every object under *prefix*; raise if the store refuses any."""
    from app.core.config import get_settings
    from app.core.dependencies import get_s3

    try:
        settings = get_settings()
        s3 = get_s3()
        for page in s3.get_paginator("list_objects_v2").paginate(
            Bucket=settings.s3_bucket_photos, Prefix=prefix
        ):
            objects = [{"Key": obj["Key"]} for obj in page.get("Contents", [])]
            if objects:
                result = s3.delete_objects(
                    Bucket=settings.s3_bucket_photos, Delete={"Objects": objects}
                )
                if result.get("Errors"):
                    raise RuntimeError(f"storage refused {len(result['Errors'])} object deletes")
    except Exception as e:
        log.warning(
            "hard_delete_diary_storage_failed", diary_id=str(diary_id), error=type(e).__name__
        )
        raise


async def hard_delete_diary(diary_id: uuid.UUID, *, even_if_not_due: bool = False) -> None:
    """Erase a diary, the photos only it uses and everything that hangs off it.

    Does nothing unless the diary is past its deadline when its row lock is held: the
    hourly job lists the due diaries first and gets here later, and a restore may have
    landed in between. *even_if_not_due* is for an account's own deletion
    (hard_delete_user), whose diaries go with it.
    """
    from sqlalchemy import delete, select

    from app.core.config import get_settings
    from app.core.dependencies import get_s3
    from app.models import (
        AuditLog,
        BackfillRun,
        Diary,
        DiaryCalendarFilter,
        DiaryPermission,
        Enrichment,
        Entry,
        EntryEditDiff,
        EntryPhoto,
        Event,
        Invitation,
        LLMGeneration,
        Party,
        PartyRsvp,
        Photo,
        PublicLink,
        ScanJob,
        ScanRun,
        WishList,
        WishListClaim,
        WishListItem,
    )

    log.info("hard_delete_diary_start", diary_id=str(diary_id))

    async with db_session() as db:
        await db.execute(GOES_WITH_IT)  # the diary's own record covers what is in it
        # Held to the commit, and taken before the first photo leaves storage, which no
        # rollback brings back. Restore takes the same lock and refuses once the deadline
        # has passed: it lands first and this stops, or it waits and finds no diary. If
        # this fails half-way the diary is still due, so nobody can restore it with
        # photos missing, and the next run finishes the job. FOR NO KEY UPDATE, as for
        # the account below. Lock order: the diary row, then the rows under it.
        diary = (
            await db.execute(
                select(Diary).where(Diary.id == diary_id).with_for_update(key_share=True)
            )
        ).scalar_one_or_none()
        if (
            diary is not None
            and not even_if_not_due
            and not (
                diary.deleted_at is not None
                and diary.hard_delete_after is not None
                and diary.hard_delete_after <= datetime.now(tz=UTC)
            )
        ):
            log.info("hard_delete_diary_skipped_not_due", diary_id=str(diary_id))
            return

        # Get all entry IDs
        entry_result = await db.execute(select(Entry.id).where(Entry.diary_id == diary_id))
        entry_ids = [r[0] for r in entry_result.fetchall()]

        # Get photos that are exclusively linked to this diary
        if entry_ids:
            # Photos attached to entries in this diary
            # Not a deleted one: its owner was told how long they can restore it, and the
            # nightly job erases it then (row 156). It only loses its link here.
            entry_photo_result = await db.execute(
                select(EntryPhoto.photo_id)
                .join(Photo, Photo.id == EntryPhoto.photo_id)
                .where(EntryPhoto.entry_id.in_(entry_ids), Photo.deleted_at.is_(None))
            )
            photo_ids_in_diary = {r[0] for r in entry_photo_result.fetchall()}

            # Photos live in a user-wide library and can be attached to entries in
            # several diaries. Only delete the ones no other diary still uses;
            # the rest just lose their entry_photos rows via the entry cascade.
            if photo_ids_in_diary:
                # Held first, then asked in a statement of its own: a photo being attached
                # to another diary at this moment is either seen below and stays, or finds
                # no photo. A new link's foreign key waits for this lock. In id order, so
                # two deletions can't wait for each other.
                await db.execute(
                    select(Photo.id)
                    .where(Photo.id.in_(photo_ids_in_diary))
                    .order_by(Photo.id)
                    .with_for_update()
                )
                shared_result = await db.execute(
                    select(EntryPhoto.photo_id)
                    .join(Entry, Entry.id == EntryPhoto.entry_id)
                    .where(
                        EntryPhoto.photo_id.in_(photo_ids_in_diary),
                        Entry.diary_id != diary_id,
                    )
                )
                photo_ids_in_diary -= {r[0] for r in shared_result.fetchall()}

            # A storage error stops the whole delete: the transaction rolls back, the
            # diary stays due, and the hourly job tries again. Deleting the rows
            # anyway would leave the objects in storage with nothing to find them.
            settings = get_settings()
            for photo_id in list(photo_ids_in_diary):
                photo_result = await db.execute(select(Photo).where(Photo.id == photo_id))
                photo = photo_result.scalar_one_or_none()
                if photo:
                    s3 = get_s3()
                    for key in [photo.s3_key, photo.thumbnail_s3_key, photo.display_s3_key]:
                        if key:
                            try:
                                s3.delete_object(Bucket=settings.s3_bucket_photos, Key=key)
                            except Exception as e:
                                log.warning(
                                    "hard_delete_diary_storage_failed",
                                    diary_id=str(diary_id),
                                    photo_id=str(photo_id),
                                    error=type(e).__name__,
                                )
                                raise

                await db.execute(delete(Photo).where(Photo.id == photo_id))

        # Cascade delete in reverse FK order
        if entry_ids:
            await db.execute(delete(EntryEditDiff).where(EntryEditDiff.entry_id.in_(entry_ids)))
            await db.execute(delete(LLMGeneration).where(LLMGeneration.entry_id.in_(entry_ids)))
            await db.execute(delete(Enrichment).where(Enrichment.entry_id.in_(entry_ids)))
            await db.execute(delete(EntryPhoto).where(EntryPhoto.entry_id.in_(entry_ids)))
            await db.execute(delete(Event).where(Event.entry_id.in_(entry_ids)))
            await db.execute(delete(Entry).where(Entry.diary_id == diary_id))

        party_ids = select(Party.id).where(Party.diary_id == diary_id)
        await db.execute(delete(PartyRsvp).where(PartyRsvp.party_id.in_(party_ids)))
        await db.execute(delete(Party).where(Party.diary_id == diary_id))
        list_ids = select(WishList.id).where(WishList.diary_id == diary_id)
        item_ids = select(WishListItem.id).where(WishListItem.wish_list_id.in_(list_ids))
        await db.execute(delete(WishListClaim).where(WishListClaim.item_id.in_(item_ids)))
        await db.execute(delete(WishListItem).where(WishListItem.wish_list_id.in_(list_ids)))
        await db.execute(delete(WishList).where(WishList.diary_id == diary_id))
        await db.execute(delete(PublicLink).where(PublicLink.diary_id == diary_id))
        await db.execute(delete(ScanRun).where(ScanRun.diary_id == diary_id))
        await db.execute(delete(BackfillRun).where(BackfillRun.diary_id == diary_id))
        await db.execute(
            delete(DiaryCalendarFilter).where(DiaryCalendarFilter.diary_id == diary_id)
        )
        await db.execute(delete(DiaryPermission).where(DiaryPermission.diary_id == diary_id))
        await db.execute(delete(Invitation).where(Invitation.diary_id == diary_id))
        await db.execute(delete(ScanJob).where(ScanJob.diary_id == diary_id))
        await db.execute(delete(Diary).where(Diary.id == diary_id))

        # Photos strangers sent through links live under guest/{diary_id}/ and have no
        # rows left to find them once the diary goes. A storage error stops the delete
        # (the transaction rolls back and the hourly job retries), as for a user.
        _scrub_prefix(f"guest/{diary_id}/", diary_id=diary_id)

        db.add(
            AuditLog(
                action="diary.hard_delete",
                target_type="diary",
                target_id=diary_id,
            )
        )

    log.info("hard_delete_diary_done", diary_id=str(diary_id))


async def hard_delete_user(user_id: uuid.UUID) -> None:
    from sqlalchemy import delete, select, update

    from app.core.auth import lock_user
    from app.core.config import get_settings
    from app.core.dependencies import get_s3
    from app.models import (
        AuditLog,
        Diary,
        MagicLinkToken,
        Notification,
        NotificationPreferences,
        OAuthToken,
        PhotoShare,
        RefreshToken,
        SocialIdentity,
        User,
    )
    from app.services.google_revoke import revoke_and_forget_google

    log.info("hard_delete_user_start", user_id=str(user_id))

    # Row 54: lock the account and check it is still due. A restore that landed after
    # the hourly job picked this account has cleared both columns; restore takes the
    # same lock and refuses once the deadline has passed, so the two never cross.
    # No row at all is a retry after a partial run: carry on and finish the cleanup.
    async with db_session() as db:
        # key_share=True renders FOR NO KEY UPDATE: it orders the four paths that lock
        # this row (restore, account delete, the Google callback, this) without
        # blocking the KEY SHARE lock foreign-key inserts take, so a refresh-token
        # rotation running at the same time cannot deadlock against it.
        account = (
            await db.execute(select(User).where(User.id == user_id).with_for_update(key_share=True))
        ).scalar_one_or_none()
        if account is not None and not (
            account.deleted_at is not None
            and account.hard_delete_after is not None
            and account.hard_delete_after <= datetime.now(tz=UTC)
        ):
            log.info("hard_delete_user_skipped_not_due", user_id=str(user_id))
            return

    # The hand-over (design: diary sharing). First the diaries the owner chose a
    # recipient for change hands; then their photos still attached in diaries they
    # don't own (those just handed over included) move to those diaries' owners. Both
    # re-check state and only copy objects, so a failure is finished by the next run;
    # the old copies go with the prefix scrub below.
    from app.workers.handover import move_departing_photos, transfer_chosen_diaries

    await transfer_chosen_diaries(user_id)
    await move_departing_photos(user_id)

    async with db_session() as db:
        # Hard delete all owned diaries first
        diary_result = await db.execute(select(Diary.id).where(Diary.owner_user_id == user_id))
        diary_ids = [r[0] for r in diary_result.fetchall()]

    for diary_id in diary_ids:
        await hard_delete_diary(diary_id, even_if_not_due=True)

    async with db_session() as db:
        await db.execute(GOES_WITH_IT)  # the account's own record covers what is in it
        # The account before its tokens, the order a token refresh takes them in.
        await lock_user(db, user_id)
        # Delete user-level data
        await db.execute(delete(Notification).where(Notification.user_id == user_id))
        await db.execute(
            delete(NotificationPreferences).where(NotificationPreferences.user_id == user_id)
        )
        # Revoke any Google grant still held (an admin delete never revoked it, and a
        # connect may have finished after the account was deleted), then forget it.
        google_tokens = (
            (
                await db.execute(
                    select(OAuthToken).where(
                        OAuthToken.user_id == user_id, OAuthToken.provider == "google"
                    )
                )
            )
            .scalars()
            .all()
        )
        for token in google_tokens:
            await revoke_and_forget_google(db, token, user_id=user_id)
        await db.execute(delete(OAuthToken).where(OAuthToken.user_id == user_id))
        await db.execute(delete(RefreshToken).where(RefreshToken.user_id == user_id))
        # magic_link_tokens has no user FK; match on the user's email. An empty
        # .where() here would delete every user's tokens.
        email_result = await db.execute(select(User.email).where(User.id == user_id))
        user_email = email_result.scalar_one_or_none()
        if user_email:
            await db.execute(delete(MagicLinkToken).where(MagicLinkToken.email == user_email))
        await db.execute(delete(SocialIdentity).where(SocialIdentity.user_id == user_id))
        # Sent from their library, these are of no diary they could go with.
        await db.execute(
            delete(PhotoShare).where(
                PhotoShare.created_by_user_id == user_id, PhotoShare.diary_id.is_(None)
            )
        )

        # Scrub the photo store: everything under {user_id}/ and tmp/{user_id}/.
        # A storage error stops the delete (the user row stays, so the hourly job
        # retries); deleting the row anyway would leave the photos in storage for good.
        try:
            settings = get_settings()
            s3 = get_s3()
            paginator = s3.get_paginator("list_objects_v2")
            for prefix in (f"{user_id}/", f"tmp/{user_id}/"):
                for page in paginator.paginate(Bucket=settings.s3_bucket_photos, Prefix=prefix):
                    objects = [{"Key": obj["Key"]} for obj in page.get("Contents", [])]
                    if objects:
                        result = s3.delete_objects(
                            Bucket=settings.s3_bucket_photos, Delete={"Objects": objects}
                        )
                        if result.get("Errors"):
                            raise RuntimeError(
                                f"storage refused {len(result['Errors'])} object deletes"
                            )
        except Exception as e:
            log.warning(
                "hard_delete_user_storage_failed", user_id=str(user_id), error=type(e).__name__
            )
            raise

        # Anonymize audit_log (null user_id, keep action/timestamp)
        await db.execute(update(AuditLog).where(AuditLog.user_id == user_id).values(user_id=None))

        await db.execute(delete(User).where(User.id == user_id))

    log.info("hard_delete_user_done", user_id=str(user_id))
