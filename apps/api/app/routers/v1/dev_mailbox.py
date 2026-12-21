"""Dev mailbox: the newest mails for an address, so browser tests can read confirm and
reset links (row 127). Not signed in on purpose: the e2e browser has no admin session.
main.py includes this router only when ENV is dev or test and RESEND_API_KEY is empty
(the log sender), so production, with or without a key, never has the route.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models import EmailOutbox

router = APIRouter(prefix="/dev", tags=["dev"])

_LIMIT = 10


class MailboxItem(BaseModel):
    kind: str
    subject: str
    text_body: str | None
    created_at: datetime


@router.get("/mailbox", response_model=list[MailboxItem])
async def mailbox(
    to: str = Query(min_length=1), db: AsyncSession = Depends(get_db, scope="function")
) -> list[MailboxItem]:
    rows = (
        await db.scalars(
            select(EmailOutbox)
            .where(func.lower(EmailOutbox.to_address) == to.strip().lower())
            .order_by(EmailOutbox.created_at.desc(), EmailOutbox.id)
            .limit(_LIMIT)
        )
    ).all()
    return [
        MailboxItem(
            kind=r.kind, subject=r.subject, text_body=r.text_body, created_at=r.created_at
        )
        for r in rows
    ]
