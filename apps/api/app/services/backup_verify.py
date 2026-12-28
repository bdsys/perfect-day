"""Check that restored photos and avatars decrypt with the current keys (row 36 drill).

A restore can look complete (rows back, objects back) and still be useless if
MASTER_SECRET is wrong or objects came back damaged. This decrypts a sample the
way the API would. Failure messages name the kind and id only, never content.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.photo_crypto import PURPOSE_FULL, decrypt_stream, unwrap_dek
from app.models import Photo, User, UserAvatar
from app.services.avatar import load_avatar
from app.services.photos import get_object_bytes


@dataclass
class VerifyReport:
    checked: int = 0
    failures: list[str] = field(default_factory=list)


def _reason(exc: Exception) -> str:
    return type(exc).__name__


def verify_photo_sample(db: Session, limit: int = 20) -> VerifyReport:
    """Decrypt every kept picture (row 94), any picture in use without a row, and up to
    *limit* of the newest finalized photos."""
    report = VerifyReport()

    # Every kept picture (row 94), then any picture in use that has no row yet (set by
    # the release before row 94 during a rollback).
    kept = db.execute(
        select(UserAvatar.id, UserAvatar.user_id, UserAvatar.s3_key, UserAvatar.dek_ciphertext)
    ).all()
    kept_keys = {key for _, _, key, _ in kept}
    for row_id, user_id, key, wrapped in kept:
        report.checked += 1
        try:
            load_avatar(key, wrapped, user_id)
        except Exception as exc:  # noqa: BLE001  # every failure is reported, none is fatal
            report.failures.append(f"avatar {user_id} {row_id}: {_reason(exc)}")

    users = db.execute(
        select(User.id, User.avatar_s3_key, User.avatar_dek_ciphertext).where(
            User.avatar_s3_key.is_not(None)
        )
    ).all()
    for user_id, key, wrapped in users:
        if key in kept_keys:
            continue
        report.checked += 1
        try:
            if wrapped is None:
                raise ValueError("no wrapped key")
            load_avatar(key, wrapped, user_id)
        except Exception as exc:  # noqa: BLE001  # every failure is reported, none is fatal
            report.failures.append(f"avatar {user_id}: {_reason(exc)}")

    photos = db.execute(
        select(Photo.id, Photo.user_id, Photo.s3_key, Photo.dek_ciphertext)
        .where(Photo.deleted_at.is_(None), Photo.finalized_at.is_not(None))
        .order_by(Photo.created_at.desc())
        .limit(limit)
    ).all()
    for photo_id, user_id, key, wrapped in photos:
        report.checked += 1
        try:
            if wrapped is None:
                raise ValueError("no wrapped key")
            decrypt_stream(get_object_bytes(key), unwrap_dek(wrapped, user_id), PURPOSE_FULL)
        except Exception as exc:  # noqa: BLE001
            report.failures.append(f"photo {photo_id}: {_reason(exc)}")

    return report


def referenced_keys(db: Session) -> set[str]:
    """Every object key the live data needs: finalized, not-deleted photos (original,
    thumbnail, display) and the pictures in use and kept (row 94) of users who are not
    deleted."""
    keys: set[str] = set()
    photos = db.execute(
        select(Photo.s3_key, Photo.thumbnail_s3_key, Photo.display_s3_key).where(
            Photo.deleted_at.is_(None), Photo.finalized_at.is_not(None)
        )
    ).all()
    for row in photos:
        keys.update(key for key in row if key)
    avatars = db.execute(
        select(User.avatar_s3_key).where(User.avatar_s3_key.is_not(None), User.deleted_at.is_(None))
    ).scalars()
    keys.update(key for key in avatars if key)
    kept = db.execute(
        select(UserAvatar.s3_key)
        .join(User, User.id == UserAvatar.user_id)
        .where(User.deleted_at.is_(None))
    ).scalars()
    keys.update(kept)
    return keys


def missing_referenced_keys(db: Session, s3, bucket: str) -> list[str]:
    """Referenced keys absent from *bucket* (a full listing, not a sample), sorted.

    The storage switch refuses to copy from a store that lacks any of them: copying
    an incomplete store exactly would delete the photos from the other one (row 41).
    """
    present: set[str] = set()
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        present.update(obj["Key"] for obj in page.get("Contents", []))
    return sorted(referenced_keys(db) - present)


def has_photo_or_avatar_rows(db: Session) -> bool:
    """True if any photo row or avatar exists, so checking nothing would be a failure."""
    photo = db.execute(select(Photo.id).limit(1)).first()
    avatar = db.execute(select(User.id).where(User.avatar_s3_key.is_not(None)).limit(1)).first()
    kept = db.execute(select(UserAvatar.id).limit(1)).first()
    return photo is not None or avatar is not None or kept is not None


def gone_kept_avatars(db: Session) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """(row id, user id) of every kept picture whose file storage says does not exist.

    Any other storage failure raises: an unreachable store must never look empty.
    """
    from app.services.avatar import avatar_object_gone

    rows = db.execute(select(UserAvatar.id, UserAvatar.user_id, UserAvatar.s3_key)).all()
    return [(row_id, user_id) for row_id, user_id, key in rows if avatar_object_gone(key)]


def forget_kept_avatars(db: Session, row_ids: list[uuid.UUID]) -> int:
    """Delete these kept-picture rows; a user whose picture in use was one of them goes
    back to the initial. The operator has looked (`manage.py avatars missing --forget`).
    Commits."""
    from app.services.deletion_records import GOES_WITH_IT

    # Nobody deleted them: an older backup that still has the file may bring them back.
    db.execute(GOES_WITH_IT)
    forgotten = 0
    for row_id in row_ids:
        row = db.get(UserAvatar, row_id)
        if row is None:
            continue
        user = db.get(User, row.user_id, with_for_update=True)
        if user is not None and user.avatar_s3_key == row.s3_key:
            user.avatar_s3_key = None
            user.avatar_dek_ciphertext = None
        db.delete(row)
        forgotten += 1
    db.commit()
    return forgotten
