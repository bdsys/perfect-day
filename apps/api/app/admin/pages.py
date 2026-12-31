"""The admin home page, the offsite-copy button (row 62) and the local AI switch (row 28)."""

from __future__ import annotations

from datetime import UTC, datetime

import structlog
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.admin import audit, backlog_page, health_watch, sessions, status_store
from app.admin.config import get_admin_settings
from app.admin.db import get_sync_session
from app.admin.guards import Admin, check_csrf, page, redirect, require_admin, safe_next
from app.admin.logs import error_summary, logs_engine, newest_line_time, quiet_rules
from app.admin.mailbox import open_message_count
from app.admin.sources import build_cards
from app.core.config import get_settings

log = structlog.get_logger()
router = APIRouter()


@router.get("/")
def home(
    request: Request,
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    now = datetime.now(UTC)
    cards = build_cards(db, sessions.get_redis_sync(), get_admin_settings(), now)
    ctx = {
        "cards": cards,
        "attention": _attention(cards, now, db),
        "audit": audit.recent(db),
        "new_messages": _new_messages(db),
        "backlog": backlog_page.summary(db, now),
    }
    return page(request, "home.html", ctx, admin)


def _attention(cards: list, now: datetime, db: Session) -> list[tuple[health_watch.Attention, str]]:
    """Row 115: the Needs attention box, each item with its "since" text. Row 117: the
    error count leaves out lines a "Don't count" rule matches. Row 120: over 24 hours."""
    engine = logs_engine()
    errors: int | None = None
    newest_error = None
    newest = None
    if engine is not None:
        try:
            errors, newest_error = error_summary(
                engine, health_watch.ERROR_WINDOW, now, quiet=quiet_rules(db)
            )
            newest = newest_line_time(engine)
        except SQLAlchemyError:
            log.warning("admin_logs_unreadable")
            errors = None
    since = health_watch.read_since(sessions.get_redis_sync())
    items = health_watch.attention(
        cards,
        since,
        errors,
        newest,
        now,
        newest_error=newest_error,
        logs_collected=engine is not None,
    )
    return [(a, health_watch.since_text(a.since, now) if a.since else "") for a in items]


def _new_messages(db: Session) -> int:
    """Row 111: a database fault must not break the home page; the cards show it."""
    try:
        return open_message_count(db)
    except Exception:
        log.exception("admin_mailbox_count_failed")
        db.rollback()
        return 0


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


@router.post("/theme")
def set_theme(
    csrf: str = Form(""),
    theme: str = Form(""),
    next: str = Form("/"),  # noqa: A002 - the form field's name
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    """Save the admin's appearance setting (row 118). It is the account's own setting,
    shared with the main site, so it is not audited: it changes no one's data."""
    check_csrf(csrf, admin.session)
    if theme not in ("system", "light", "dark"):
        raise HTTPException(status_code=400, detail="Bad theme")
    admin.user.theme = theme  # loaded by require_admin in this same session
    db.commit()
    return redirect(safe_next(next))


@router.post("/llm-gateway")
def set_llm_gateway(
    csrf: str = Form(""),
    enabled: str = Form(""),
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    """Turn the local AI gateway on or off for the next draft (row 28).

    The form names the state it wants, so a double submit or a second tab never flips it
    back. Does nothing while the gateway is not set up: the card offers no button then.
    """
    check_csrf(csrf, admin.session)
    if not get_settings().llm_gateway_url or enabled not in ("on", "off"):
        return redirect("/")
    on = enabled == "on"
    status_store.set_status(db, status_store.LLM_GATEWAY, {"enabled": on}, datetime.now(UTC))
    audit.record(db, admin.user.id, "admin.llm_gateway.on" if on else "admin.llm_gateway.off")
    return redirect("/")
