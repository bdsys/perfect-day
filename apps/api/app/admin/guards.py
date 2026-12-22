"""What every admin page checks: a live session, an active admin, CSRF, a fresh password.

(tracker row 62)
"""

from __future__ import annotations

import hmac
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from app.admin import sessions
from app.admin.db import get_sync_session
from app.admin.templating import templates
from app.core.auth import deletion_state
from app.models import User


class RedirectTo(Exception):  # noqa: N818  # control flow, not an error
    def __init__(self, url: str) -> None:
        self.url = url


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


@dataclass
class Admin:
    user: User
    session: sessions.AdminSession
    token: str


def active_admin(user: User | None) -> bool:
    return user is not None and user.is_admin and deletion_state(user) == "active"


def require_admin(
    request: Request, db: Session = Depends(get_sync_session, scope="function")
) -> Admin:
    token = request.cookies.get(sessions.COOKIE, "")
    s = sessions.load_session(sessions.get_redis_sync(), token, datetime.now(UTC))
    if s is None:
        raise RedirectTo("/login")
    user = db.get(User, s.user_id)
    if not active_admin(user):
        sessions.end_session(sessions.get_redis_sync(), token)
        raise RedirectTo("/login")
    assert user is not None
    return Admin(user=user, session=s, token=token)


def check_csrf(form_value: str, s: sessions.AdminSession) -> None:
    if not form_value or not hmac.compare_digest(form_value, s.csrf):
        raise HTTPException(status_code=403, detail="Forbidden")


def safe_next(url: str | None) -> str:
    """A path on this panel only; anything else goes to the home page."""
    if (
        not url
        or not url.startswith("/")
        or url.startswith("//")
        or "\\" in url
        or any(ord(c) < 32 for c in url)  # browsers drop tabs and line breaks
    ):
        return "/"
    return url


def require_fresh_password(s: sessions.AdminSession, next_url: str) -> None:
    if sessions.needs_reauth(s, datetime.now(UTC)):
        raise RedirectTo(f"/reauth?next={quote(safe_next(next_url), safe='/')}")


def page(
    request: Request,
    name: str,
    context: dict[str, Any] | None = None,
    admin: Admin | None = None,
    status_code: int = 200,
) -> Response:
    ctx = dict(context or {})
    ctx["signed_in"] = admin is not None
    if admin is not None:
        ctx["csrf"] = admin.session.csrf
        ctx["admin_email"] = admin.user.email
        # Row 118: the account's appearance setting, shared with the main site. Read on
        # every page, so a change on either site shows on the next load.
        ctx["theme"] = admin.user.theme
        ctx["theme_attr"] = admin.user.theme if admin.user.theme in ("light", "dark") else None
        query = request.url.query
        ctx["theme_next"] = request.url.path + (f"?{query}" if query else "")
    return templates.TemplateResponse(request, name, ctx, status_code=status_code)
