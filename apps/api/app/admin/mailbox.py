"""The Mailbox: families' messages to the developers (tracker row 111).

Andrew reads them here and replies by email from pd@bdsys.net, outside Perfect Day.
Marking one done is audited without its text.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import Response
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, joinedload

from app.admin import audit
from app.admin.db import get_sync_session
from app.admin.guards import Admin, check_csrf, page, redirect, require_admin
from app.models import DeveloperMessage

router = APIRouter()


def open_message_count(db: Session) -> int:
    """Messages not yet marked done: the home page's "N new messages"."""
    return (
        db.scalar(
            select(func.count())
            .select_from(DeveloperMessage)
            .where(DeveloperMessage.done_at.is_(None))
        )
        or 0
    )


def mailto(address: str) -> str:
    """A mailto: link that opens the right address even with + or quotes in it."""
    return "mailto:" + quote(address, safe="@")


def _messages(db: Session, *, done: bool) -> list[DeveloperMessage]:
    q = select(DeveloperMessage).options(joinedload(DeveloperMessage.user))
    if done:
        q = q.where(DeveloperMessage.done_at.is_not(None)).order_by(DeveloperMessage.done_at.desc())
    else:
        q = q.where(DeveloperMessage.done_at.is_(None)).order_by(DeveloperMessage.created_at.desc())
    return list(db.scalars(q))


@router.get("/mailbox")
def mailbox_page(
    request: Request,
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    ctx = {"open": _messages(db, done=False), "done": _messages(db, done=True), "mailto": mailto}
    return page(request, "mailbox.html", ctx, admin)


@router.post("/mailbox/{message_id}/done")
def mark_done(
    message_id: uuid.UUID,
    csrf: str = Form(""),
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    check_csrf(csrf, admin.session)
    result = db.execute(
        update(DeveloperMessage)
        .where(DeveloperMessage.id == message_id, DeveloperMessage.done_at.is_(None))
        .values(done_at=datetime.now(UTC))
    )
    db.commit()
    if getattr(result, "rowcount", 0):  # a second click or tab changes nothing
        audit.record(db, admin.user.id, "admin.message.done", "developer_message", message_id)
    return redirect("/mailbox")
