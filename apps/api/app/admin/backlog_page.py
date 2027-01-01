"""The admin panel's Backlog page and status report (tracker row 171). Read-only: the
backlog is changed with scripts/backlog.py, on the public `backlog` branch.

Everything shown comes from a public branch, so it is untrusted: the templates escape it,
and a copy that can't be read gives a plain sentence, never a broken page.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.admin.backlog_files import ANDREW, CLOSED, ID_RE, BadItem, parse_item
from app.admin.backlog_report import MergedPr, Report, build_report
from app.admin.backlog_source import stored_live, stored_prs
from app.admin.config import get_admin_settings
from app.admin.db import get_sync_session
from app.admin.guards import Admin, page, require_admin
from app.admin.status_store import BACKLOG, BACKLOG_LIVE, BACKLOG_PRS, get_status

log = structlog.get_logger()
router = APIRouter()

NOT_READ_HERE = "The backlog isn't read on this computer."
NOTHING_YET = "Nothing has been read from GitHub yet."


def ago(when: datetime, now: datetime) -> str:
    delta = now - when
    if delta < timedelta(hours=1):
        return f"{max(int(delta.total_seconds() // 60), 0)} min ago"
    if delta < timedelta(days=2):
        return f"{int(delta.total_seconds() // 3600)} h ago"
    return f"{delta.days} days ago"


def _stored(db: Session) -> tuple[dict[str, str], datetime | None]:
    """The last good copy of the branch, or nothing."""
    value = get_status(db, BACKLOG)
    if value is None:
        return {}, None
    fetched_at = datetime.fromisoformat(value["fetched_at"]).astimezone(UTC)
    return {str(path): str(text) for path, text in value["files"].items()}, fetched_at


def _stored_prs(db: Session) -> tuple[list[MergedPr], datetime | None]:
    value = get_status(db, BACKLOG_PRS)
    if value is None:
        return [], None
    return stored_prs(value), datetime.fromisoformat(value["fetched_at"]).astimezone(UTC)


def _read(db: Session, now: datetime) -> tuple[dict[str, str], Report, dict[str, str]]:
    """The files, the report, and how old each of the two copies is, in words. A fault here
    must not break a page, least of all the home page."""
    files: dict[str, str] = {}
    prs: list[MergedPr] = []
    fetched_at = prs_fetched_at = live = None
    try:
        files, fetched_at = _stored(db)
        prs, prs_fetched_at = _stored_prs(db)
        live = stored_live(get_status(db, BACKLOG_LIVE))
    except Exception as e:
        log.warning("admin_backlog_copy_unreadable", error=type(e).__name__)
        db.rollback()
    report = build_report(files, prs, fetched_at, now, prs_fetched_at=prs_fetched_at, live=live)
    ages = {
        "age": ago(fetched_at, now) if fetched_at else "never",
        "prs_age": ago(prs_fetched_at, now) if prs_fetched_at else "never",
    }
    return files, report, ages


def summary(db: Session, now: datetime) -> dict[str, Any] | None:
    """For the home page's card; None where the backlog isn't read, or can't be."""
    if not get_admin_settings().admin_backlog_repo:
        return None
    _, report, ages = _read(db, now)
    return {"report": report, **ages} if report.fetched_at else None


@router.get("/backlog")
def backlog_page(
    request: Request,
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    now = datetime.now(UTC)
    if not get_admin_settings().admin_backlog_repo:
        return page(request, "backlog.html", {"message": NOT_READ_HERE}, admin)
    files, report, ages = _read(db, now)
    if report.fetched_at is None:
        return page(request, "backlog.html", {"message": NOTHING_YET}, admin)
    ctx = {
        "message": None,
        "report": report,
        **ages,
        "has_page": {i for i in _ids(files) if ID_RE.match(i)},
        "closed": CLOSED,
        "repo_url": f"https://github.com/{get_admin_settings().admin_backlog_repo}",
        "andrew": ANDREW,
    }
    return page(request, "backlog.html", ctx, admin)


def _ids(files: dict[str, str]) -> set[str]:
    return {p.removeprefix("items/").removesuffix(".md") for p in files if p.startswith("items/")}


@router.get("/backlog/{item_id}")
def backlog_item_page(
    item_id: str,
    request: Request,
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    repo = get_admin_settings().admin_backlog_repo
    if not repo or not ID_RE.match(item_id):
        raise HTTPException(status_code=404, detail="No such item")
    now = datetime.now(UTC)
    files, report, _ = _read(db, now)
    text = files.get(f"items/{item_id}.md")
    if text is None:
        raise HTTPException(status_code=404, detail="No such item")
    try:
        item, problem = parse_item(item_id, text), None
    except BadItem as e:
        item, problem = None, str(e)
    ctx = {
        "item_id": item_id,
        "item": item,
        "problem": problem,
        "raw": text,
        "flags": [f.reason for f in report.flags if f.item_id == item_id] if item else [],
        "repo_url": f"https://github.com/{repo}",
        "andrew": ANDREW,
    }
    return page(request, "backlog_item.html", ctx, admin)
