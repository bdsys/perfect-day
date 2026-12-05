"""Helpers for the admin panel's integration tests (tracker row 62)."""

from __future__ import annotations

import re
import uuid

from httpx import AsyncClient
from sqlalchemy.orm import Session

ADMIN_PASSWORD = "correct horse battery"  # noqa: S105

_CSRF = re.compile(r'name="csrf" value="([^"]+)"')


def csrf_from(html: str) -> str:
    m = _CSRF.search(html)
    assert m, "no csrf field on the page"
    return m.group(1)


def make_admin(sync_engine, email: str = "op@example.com", password: str = ADMIN_PASSWORD, **kw):
    from app.core.security import hash_password
    from app.models import User

    with Session(sync_engine) as db:
        u = User(
            id=uuid.uuid4(),
            email=email,
            password_hash=hash_password(password),
            is_admin=kw.pop("is_admin", True),
            **kw,
        )
        db.add(u)
        db.commit()
        return u.id


async def post_login(client: AsyncClient, email: str, password: str):
    page = await client.get("/login")
    return await client.post(
        "/login", data={"email": email, "password": password, "csrf": csrf_from(page.text)}
    )


async def admin_sign_in(
    client: AsyncClient, email: str = "op@example.com", password: str = ADMIN_PASSWORD
) -> str:
    """Signs in and returns the CSRF token for the session's forms."""
    r = await post_login(client, email, password)
    assert r.status_code == 303, r.text
    home = await client.get("/")
    assert home.status_code == 200, home.text
    return csrf_from(home.text)
