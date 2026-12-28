"""Families message the developers (tracker row 111).

Signed in only. Messages are read in the admin panel's Mailbox and answered by email
from pd@bdsys.net, outside Perfect Day. They are never sent to the AI or shown to any
user, and only a message's id and length are logged, never its text or callback email.
The sender's IP, country and browser are saved with it, for troubleshooting (row 123).
Spec: docs/superpowers/specs/2026-12-15-developer-mailbox-design.md
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user_before_agreeing
from app.core.database import get_db
from app.core.text import InputModel
from app.models import DeveloperMessage, User

log = structlog.get_logger()
router = APIRouter(tags=["developer-messages"])

MAX_BODY = 5000
PER_DAY = 3  # per account, rolling 24 hours (Andrew, 2026-12-15)
MAX_BROWSER = 300
_COUNTRY = re.compile(r"[A-Z0-9]{2}")


class DeveloperMessageIn(InputModel):
    body: Annotated[str, Field(max_length=MAX_BODY + 200)]
    callback_email: Annotated[EmailStr, Field(max_length=320)]

    @field_validator("body")
    @classmethod
    def _trimmed(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("the message is empty")
        if len(v) > MAX_BODY:
            raise ValueError(f"the message is longer than {MAX_BODY} characters")
        return v


class DeveloperMessageOut(BaseModel):
    id: uuid.UUID
    created_at: datetime


def sender_facts(request: Request) -> tuple[str | None, str | None, str | None]:
    """IP, country, browser as saved with a message; None for what isn't known.

    The address is the visitor's own (row 71). Cloudflare adds the country; there is none
    in dev or on the home network.
    """
    ip = request.client.host if request.client else None
    country = request.headers.get("CF-IPCountry", "")
    browser = request.headers.get("User-Agent", "")[:MAX_BROWSER]
    return ip, country if _COUNTRY.fullmatch(country) else None, browser or None


@router.post("/developer-messages", status_code=201, response_model=DeveloperMessageOut)
async def send_developer_message(
    payload: DeveloperMessageIn,
    request: Request,
    user: User = Depends(get_current_user_before_agreeing),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> DeveloperMessageOut:
    # One message at a time per account, so messages sent at once can't all pass the count.
    # Held until the commit below.
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('developer_messages:' || :uid))"),
        {"uid": str(user.id)},
    )
    since = datetime.now(UTC) - timedelta(hours=24)
    sent = (
        await db.execute(
            select(func.count())
            .select_from(DeveloperMessage)
            .where(DeveloperMessage.user_id == user.id, DeveloperMessage.created_at > since)
        )
    ).scalar_one()
    if sent >= PER_DAY:
        raise HTTPException(status_code=429, detail={"code": "too_many_messages"})
    ip, country, browser = sender_facts(request)
    message = DeveloperMessage(
        id=uuid.uuid4(),
        user_id=user.id,
        callback_email=str(payload.callback_email),
        body=payload.body,
        sender_ip=ip,
        sender_country=country,
        sender_browser=browser,
    )
    db.add(message)
    await db.commit()
    await db.refresh(message)
    log.info("developer_message_received", message_id=str(message.id), length=len(message.body))
    return DeveloperMessageOut(id=message.id, created_at=message.created_at)
