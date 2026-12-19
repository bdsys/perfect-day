"""Requests by IP: what a message's sender was doing, from the edge's log (tracker row 123).

The Logs page shows raw lines; this reads the edge's request lines for one address as a
table. An address never goes in this page's own web address, which the edge would log: a
message is looked up by its id, and the form posts.
"""

from __future__ import annotations

import ipaddress
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import Response
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.admin.db import get_sync_session
from app.admin.guards import Admin, check_csrf, page, require_admin
from app.admin.logs import logs_engine
from app.models import DeveloperMessage

router = APIRouter()

LIMIT = 500  # most requests shown
PERIODS = {1: "1 hour", 6: "6 hours", 24: "1 day", 168: "7 days"}
# The edge logs a request when it ends, so the message's own is a moment after it was saved.
AFTER_MESSAGE = timedelta(minutes=1)

# Only each request's own line: one Caddy can't pass on also gets an error line that holds it.
_FIND = text(
    "SELECT time, data->>'message' FROM log_lines "
    "WHERE data->>'service' = 'edge' AND time > :start AND time <= :until "
    "AND strpos(data->>'message', :ip) > 0 AND strpos(data->>'message', :own) > 0 "
    "ORDER BY time DESC LIMIT :limit"
)


@dataclass(frozen=True)
class SeenRequest:
    time: datetime
    host: str
    method: str
    path: str  # without what follows the ?
    status: int


def _parse(time: datetime, message: str) -> SeenRequest | None:
    """One of Caddy's request lines; None for any other line."""
    try:
        line = json.loads(message)
        r = line["request"]
        path = str(r["uri"]).split("?")[0]
        return SeenRequest(
            time.replace(tzinfo=UTC), str(r["host"]), str(r["method"]), path, int(line["status"])
        )
    except (ValueError, KeyError, TypeError):
        return None


def requests_from(
    engine: Engine, ip: str, until: datetime, hours: int
) -> tuple[list[SeenRequest], bool]:
    """Newest first, and whether there were more than LIMIT. Stored times are UTC, no zone."""
    end = until.astimezone(UTC).replace(tzinfo=None)
    params = {
        "start": end - timedelta(hours=hours),
        "until": end,
        "ip": f'"client_ip":"{ip}"',
        "own": '"msg":"handled request"',
        "limit": LIMIT + 1,
    }
    with engine.connect() as conn:
        rows = conn.execute(_FIND, params).all()
    found = [r for t, message in rows[:LIMIT] if (r := _parse(t, message)) is not None]
    return found, len(rows) > LIMIT


def _show(
    request: Request,
    admin: Admin,
    *,
    ip: str = "",
    until: datetime | None = None,
    hours: int = 1,
    error: str | None = None,
) -> Response:
    ctx: dict[str, Any] = {
        "ip": ip,
        "until": until,
        "hours": hours,
        "periods": PERIODS,
        "limit": LIMIT,
        "error": error,
        "found": None,
    }
    if ip and not error:
        engine = logs_engine()
        if engine is None:
            ctx["error"] = "not_collected"
        else:
            try:
                ctx["found"], ctx["more"] = requests_from(
                    engine, ip, until or datetime.now(UTC), hours
                )
            except SQLAlchemyError:
                ctx["error"] = "unreadable"
    status = 400 if error in ("ip", "until") else 200
    return page(request, "requests_by_ip.html", ctx, admin, status)


@router.get("/logs/requests")
def requests_page(
    request: Request,
    message: str = "",
    admin: Admin = Depends(require_admin),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    """The empty form, or with a message's id its sender's requests before it was sent."""
    if not message:
        return _show(request, admin)
    try:
        m = db.get(DeveloperMessage, uuid.UUID(message))
    except ValueError:
        m = None
    if m is None or not m.sender_ip:
        return _show(request, admin, error="no_ip")
    return _show(request, admin, ip=m.sender_ip, until=m.created_at + AFTER_MESSAGE)


@router.post("/logs/requests")
def search(
    request: Request,
    csrf: str = Form(""),
    ip: str = Form(""),
    until: str = Form(""),
    hours: str = Form(""),
    admin: Admin = Depends(require_admin),
) -> Response:
    check_csrf(csrf, admin.session)
    period = int(hours) if hours in {str(h) for h in PERIODS} else 1
    try:
        address = str(ipaddress.ip_address(ip.strip()))
    except ValueError:
        return _show(request, admin, ip=ip.strip()[:64], hours=period, error="ip")
    end = None
    if until.strip():
        try:
            end = datetime.fromisoformat(until.strip())
            end = end.replace(tzinfo=UTC) if end.tzinfo is None else end.astimezone(UTC)
        except (ValueError, OverflowError):
            return _show(request, admin, ip=address, hours=period, error="until")
        if end.year < 2000:  # a slip of the keyboard; far enough back the sum has no date
            return _show(request, admin, ip=address, hours=period, error="until")
        end = end.replace(second=59, microsecond=999999)  # the whole of the minute picked
    return _show(request, admin, ip=address, until=end, hours=period)
