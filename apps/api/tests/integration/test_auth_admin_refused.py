"""Admin accounts can't use the public site (tracker row 62).

The admin panel's password then can't be guessed through the public API, and a public
session can never be an admin's. The answer is the same as for a wrong password.
"""

from __future__ import annotations

from unittest.mock import patch

import httpx
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import SocialIdentity, User
from tests.integration.photo_helpers import PASSWORD, register_and_login


def _detail(r: httpx.Response) -> str:
    return r.json()["error"]["message"]


async def _make_admin(db: AsyncSession, email: str) -> None:
    await db.execute(update(User).where(User.email == email).values(is_admin=True))
    await db.commit()


async def test_login_refuses_admin_with_right_password(client: AsyncClient, db_session):
    await register_and_login(client, "op@example.com")
    client.cookies.clear()
    await _make_admin(db_session, "op@example.com")
    r = await client.post("/v1/auth/login", json={"email": "op@example.com", "password": PASSWORD})
    assert r.status_code == 401
    assert _detail(r) == "invalid_credentials"
    assert "refresh_token" not in r.cookies


async def test_refresh_refuses_admin(client: AsyncClient, db_session):
    r = await client.post(
        "/v1/auth/register",
        json={"ai_agreement": True, "email": "op2@example.com", "password": PASSWORD},
    )
    token = r.cookies["refresh_token"]
    await _make_admin(db_session, "op2@example.com")
    # The cookie is Secure, so the http:// test client never sends it on its own.
    client.cookies.clear()
    r = await client.post("/v1/auth/refresh", headers={"Cookie": f"refresh_token={token}"})
    assert r.status_code == 401
    assert _detail(r) == "unauthorized"


async def test_refresh_grace_path_refuses_admin(client: AsyncClient, db_session):
    r = await client.post(
        "/v1/auth/register",
        json={"ai_agreement": True, "email": "op4@example.com", "password": PASSWORD},
    )
    first = r.cookies["refresh_token"]
    client.cookies.clear()
    rotated = await client.post("/v1/auth/refresh", headers={"Cookie": f"refresh_token={first}"})
    assert rotated.status_code == 200, rotated.text
    await _make_admin(db_session, "op4@example.com")
    # Replaying the just-rotated token inside the grace window takes the grace path.
    client.cookies.clear()
    r = await client.post("/v1/auth/refresh", headers={"Cookie": f"refresh_token={first}"})
    assert r.status_code == 401
    assert _detail(r) == "unauthorized"


async def test_google_signin_refuses_admin_identity(client: AsyncClient, db_session):
    email = "op3@example.com"
    await register_and_login(client, email)
    uid = (await db_session.execute(select(User.id).where(User.email == email))).scalar_one()
    db_session.add(SocialIdentity(user_id=uid, provider="google", provider_user_id="g-admin"))
    await db_session.commit()
    await _make_admin(db_session, email)
    id_info = {"sub": "g-admin", "email": email, "email_verified": True}
    with patch("app.routers.v1.auth.google_id_token.verify_oauth2_token", return_value=id_info):
        r = await client.post("/v1/auth/social/google", json={"id_token": "t"})
    assert r.status_code == 401
    assert _detail(r) == "invalid_credentials"


async def test_login_still_works_for_plain_user(client: AsyncClient):
    await register_and_login(client, "plain@example.com")
    r = await client.post(
        "/v1/auth/login", json={"email": "plain@example.com", "password": PASSWORD}
    )
    assert r.status_code == 200
