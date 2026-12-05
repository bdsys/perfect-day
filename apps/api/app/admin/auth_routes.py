"""Sign in, sign out and asking for the password again (tracker row 62)."""

from __future__ import annotations

import hmac
import secrets
from datetime import UTC, datetime
from functools import lru_cache

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin import audit, sessions
from app.admin.db import get_sync_session
from app.admin.guards import (
    Admin,
    active_admin,
    check_csrf,
    page,
    redirect,
    require_admin,
    safe_next,
)
from app.core.security import hash_password, verify_password
from app.models import User

router = APIRouter()

WRONG = "Wrong email or password."
LOCKED = "Too many tries. Try again in 15 minutes."


@lru_cache
def _dummy_hash() -> str:
    # A wrong email costs the same time as a wrong password.
    return hash_password(secrets.token_urlsafe(16))


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _login_page(request: Request, error: str | None = None, status_code: int = 200) -> Response:
    token = secrets.token_urlsafe(32)
    ctx = {"login_csrf": token, "error": error}
    resp = page(request, "login.html", ctx, status_code=status_code)
    resp.set_cookie(
        sessions.LOGIN_COOKIE, token, httponly=True, samesite="strict", secure=False, path="/"
    )
    return resp


@router.get("/login")
def login_form(request: Request) -> Response:
    return _login_page(request)


@router.post("/login")
def login(
    request: Request,
    email: str = Form(""),
    password: str = Form(""),
    csrf: str = Form(""),
    db: Session = Depends(get_sync_session, scope="function"),
) -> Response:
    cookie = request.cookies.get(sessions.LOGIN_COOKIE, "")
    if not cookie or not csrf or not hmac.compare_digest(cookie, csrf):
        raise HTTPException(status_code=403, detail="Forbidden")
    r = sessions.get_redis_sync()
    ip = _client_ip(request)
    if sessions.is_locked(r, ip):
        return _login_page(request, LOCKED, status_code=429)

    user = db.scalars(select(User).where(User.email == email.strip().lower())).first()
    stored = user.password_hash if user is not None and user.password_hash else None
    password_ok = verify_password(password, stored or _dummy_hash())
    if not (stored and password_ok and active_admin(user)):
        sessions.record_failure(r, ip)
        return _login_page(request, WRONG, status_code=401)
    assert user is not None

    sessions.clear_failures(r, ip)
    token, _ = sessions.create_session(r, user.id, datetime.now(UTC))
    audit.record(db, user.id, "admin.session.sign_in")
    resp = redirect("/")
    resp.set_cookie(
        sessions.COOKIE, token, httponly=True, samesite="strict", secure=False, path="/"
    )
    resp.delete_cookie(sessions.LOGIN_COOKIE, path="/")
    return resp


@router.post("/logout")
def logout(csrf: str = Form(""), admin: Admin = Depends(require_admin)) -> Response:
    check_csrf(csrf, admin.session)
    sessions.end_session(sessions.get_redis_sync(), admin.token)
    resp = redirect("/login")
    resp.delete_cookie(sessions.COOKIE, path="/")
    return resp


@router.get("/reauth")
def reauth_form(
    request: Request,
    next: str = "/",  # noqa: A002
    admin: Admin = Depends(require_admin),
) -> Response:
    return page(request, "reauth.html", {"next": safe_next(next), "error": None}, admin)


@router.post("/reauth")
def reauth(
    request: Request,
    password: str = Form(""),
    csrf: str = Form(""),
    next: str = Form("/"),  # noqa: A002
    admin: Admin = Depends(require_admin),
) -> Response:
    check_csrf(csrf, admin.session)
    r = sessions.get_redis_sync()
    ip = _client_ip(request)
    if sessions.is_locked(r, ip):
        return page(request, "reauth.html", {"next": safe_next(next), "error": LOCKED}, admin, 429)
    if not (admin.user.password_hash and verify_password(password, admin.user.password_hash)):
        sessions.record_failure(r, ip)
        return page(request, "reauth.html", {"next": safe_next(next), "error": WRONG}, admin, 401)
    sessions.clear_failures(r, ip)
    sessions.mark_reauth(r, admin.token, datetime.now(UTC))
    return redirect(safe_next(next))
