"""Photo requests ("Ask for photos"): the owner's and editors' endpoints."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models import PhotoRequest, PublicLink, User
from app.routers.v1.diaries import _get_diary_or_404
from app.services.photo_requests import (
    PhotoRequestCreate,
    PhotoRequestOut,
    check_day,
    ensure_photo_request_allowed,
    load_request,
    new_request,
    photo_request_out,
    request_live,
)
from app.services.public_links import create_link, ensure_owner_display_name, revoke_links
from app.services.read_only import ensure_diary_writable

router = APIRouter(tags=["photo-requests"])


def _now() -> datetime:
    """The clock for this router; tests replace it."""
    return datetime.now(tz=UTC)


def _require_manager(role: str | None) -> None:
    if role == "viewer":
        raise HTTPException(status_code=403, detail="forbidden")


@router.post(
    "/diaries/{diary_id}/photo-requests",
    response_model=PhotoRequestOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_photo_request(
    diary_id: uuid.UUID,
    body: PhotoRequestCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> PhotoRequestOut:
    diary, role = await _get_diary_or_404(diary_id, user, db)
    _require_manager(role)
    now = _now()
    await ensure_diary_writable(db, diary)
    await ensure_owner_display_name(db, diary, caller_is_owner=role is None)
    check_day(body.day, diary.timezone, now)
    await ensure_photo_request_allowed(db, diary, now)
    req = new_request(diary, body.day, user, now)
    db.add(req)
    await db.flush()
    await create_link(db, diary_id=diary.id, kind="photo_request", target_id=req.id)
    out = await photo_request_out(db, req)
    await db.commit()
    return out


@router.get("/diaries/{diary_id}/photo-requests", response_model=list[PhotoRequestOut])
async def list_photo_requests(
    diary_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> list[PhotoRequestOut]:
    _, role = await _get_diary_or_404(diary_id, user, db)
    _require_manager(role)
    now = _now()
    rows = (
        (
            await db.execute(
                select(PhotoRequest)
                .join(
                    PublicLink,
                    (PublicLink.kind == "photo_request")
                    & (PublicLink.target_id == PhotoRequest.id),
                )
                .where(
                    PhotoRequest.diary_id == diary_id,
                    PublicLink.revoked_at.is_(None),
                    PhotoRequest.expires_at > now,
                )
                .order_by(PhotoRequest.expires_at, PhotoRequest.created_at)
            )
        )
        .scalars()
        .all()
    )
    return [await photo_request_out(db, r) for r in rows if request_live(r, now)]


@router.delete("/photo-requests/{request_id}", status_code=status.HTTP_204_NO_CONTENT)
async def turn_off_photo_request(
    request_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    """Turn the link off. The row and any photos sent through it stay."""
    req = await load_request(db, request_id)
    _, role = await _get_diary_or_404(req.diary_id, user, db)
    _require_manager(role)
    await revoke_links(db, kind="photo_request", target_id=req.id)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
