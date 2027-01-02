"""A diary's waiting drafts in full, to read and publish one after another."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models import Entry, User
from app.routers.v1.diaries import _get_diary_or_404
from app.routers.v1.entries import ENTRY_LOADS, EntryOut, _entry_out_from_orm
from app.services import self_share
from app.services.ai_draft_jobs import ai_statuses
from app.services.draft_review import AudienceOut, audience
from app.services.plan_view import OwnerPlanOut, owner_plan_out
from app.services.tagged_entry import guests

router = APIRouter(prefix="/diaries", tags=["entries"])

# Oldest day first. `id` last, so the order is total and a cursor resumes at one place.
_REVIEW_ORDER = (Entry.entry_date, Entry.created_at, Entry.id)


class WaitingDraftsOut(BaseModel):
    entries: list[EntryOut]
    next_cursor: uuid.UUID | None
    audience: AudienceOut
    plan: OwnerPlanOut
    temperature_unit: Literal["F", "C"]  # the diary owner's


@router.get("/{diary_id}/drafts", response_model=WaitingDraftsOut)
async def waiting_drafts(
    diary_id: uuid.UUID,
    cursor: uuid.UUID | None = None,
    limit: int = Query(20, ge=1, le=50),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> WaitingDraftsOut:
    """Owner and editors only; a viewer gets the 404 a stranger gets.

    `cursor` is the last entry of the previous page. It may have been published or put in
    the trash since: only its place in the order is used.
    """
    diary, role = await _get_diary_or_404(diary_id, user, db)
    if role == "viewer":
        raise HTTPException(status_code=404, detail="not_found")

    q = (
        select(Entry)
        .options(*ENTRY_LOADS)
        .where(Entry.diary_id == diary_id, Entry.status == "draft", Entry.deleted_at.is_(None))
    )
    if cursor is not None:
        after = (
            await db.execute(
                select(*_REVIEW_ORDER).where(Entry.id == cursor, Entry.diary_id == diary_id)
            )
        ).one_or_none()
        if after is None:
            raise HTTPException(status_code=400, detail="invalid_cursor")
        types = [column.type for column in _REVIEW_ORDER]
        q = q.where(tuple_(*_REVIEW_ORDER) > tuple_(*after, types=types))

    found = list((await db.execute(q.order_by(*_REVIEW_ORDER).limit(limit + 1))).scalars())
    page = found[:limit]
    statuses = await ai_statuses(db, [e.id for e in page])
    tagged = await guests(db, [e.id for e in page], diary, user)
    sharing = await self_share.states(db, diary, page)
    owner = await db.get(User, diary.owner_user_id)
    return WaitingDraftsOut(
        entries=[
            _entry_out_from_orm(e, diary, can_edit=True, exact_places=role is None).model_copy(
                update={
                    "ai_status": statuses.get(e.id),
                    "guests": tagged[e.id],
                    "self_share": sharing[e.id],
                }
            )
            for e in page
        ],
        next_cursor=page[-1].id if len(found) > limit else None,
        audience=await audience(db, diary, user),
        plan=await owner_plan_out(db, diary),
        temperature_unit="C" if owner and owner.temperature_unit == "C" else "F",
    )
