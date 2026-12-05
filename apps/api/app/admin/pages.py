"""The admin home page and the offsite-copy button (tracker row 62)."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.admin import audit, sessions, status_store
from app.admin.config import get_admin_settings
from app.admin.db import get_sync_session
from app.admin.guards import Admin, check_csrf, page, redirect, require_admin
from app.admin.sources import build_cards

router = APIRouter()


@router.get("/")
def home(
    request: Request,
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    now = datetime.now(UTC)
    cards = build_cards(db, sessions.get_redis_sync(), get_admin_settings(), now)
    return page(request, "home.html", {"cards": cards, "audit": audit.recent(db)}, admin)


@router.post("/offsite")
def record_offsite(
    csrf: str = Form(""),
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    check_csrf(csrf, admin.session)
    now = datetime.now(UTC)
    status_store.set_status(db, status_store.OFFSITE, {"date": now.date().isoformat()}, now)
    audit.record(db, admin.user.id, "admin.offsite.record")
    return redirect("/")
