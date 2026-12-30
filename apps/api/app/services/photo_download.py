"""Several of a person's own photos in one zip file: the originals, as they were uploaded,
with the date and place the camera wrote in them (row 156, step two; Andrew, 2026-12-30).

The ticket it is fetched with: `download_ticket.py`. How it is made and sent: `zip_stream.py`.

Design: docs/superpowers/specs/2026-12-30-photo-manager-step-2-design.md § Downloading.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import tzinfo

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Photo
from app.services.photo_library import in_library
from app.services.zip_stream import ENDING, PhotoFile


class PhotosWanted(BaseModel):
    photo_ids: list[uuid.UUID]
    zone: str  # to name the photos in


async def files_of(
    db: AsyncSession, user_id: uuid.UUID, ids: Sequence[uuid.UUID], zone: tzinfo
) -> list[PhotoFile]:
    """Those that are still in their library, oldest first."""
    photos = await db.scalars(
        select(Photo)
        .where(
            Photo.id.in_(ids),
            in_library(user_id),
            Photo.deleted_at.is_(None),
            Photo.dek_ciphertext.is_not(None),
        )
        .order_by(Photo.taken_at.nulls_last(), Photo.created_at, Photo.id)
    )
    files: list[PhotoFile] = []
    taken: set[str] = set()
    for photo in photos:
        assert photo.dek_ciphertext is not None
        at = photo.taken_at.astimezone(zone) if photo.taken_at else None
        stem = f"{at:%Y-%m-%d %H.%M.%S}" if at else "No date"
        ending = ENDING.get(photo.mime_type or "", "jpg")
        name, n = f"{stem}.{ending}", 1
        while name in taken:
            n += 1
            name = f"{stem} ({n}).{ending}"
        taken.add(name)
        files.append(PhotoFile(name, at, photo.s3_key, photo.dek_ciphertext, user_id))
    return files
