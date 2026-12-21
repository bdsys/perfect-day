"""Signing out everywhere takes effect at once, not up to 15 minutes later.

A password reset, a Google sign-in that claims an unconfirmed account, and "Sign out of
all devices" revoke every refresh token. An access token already handed out used to keep
working until it expired (15 minutes). Each account now has a session version, stamped
into every access token; those three raise it, so an older token is refused on its next
request.
"""

from __future__ import annotations

import re
import uuid
from unittest.mock import patch

from sqlalchemy import select

from app.core.security import create_access_token
from app.models import EmailOutbox, User
from tests.integration.sharing_helpers import PASSWORD

NEW_PASSWORD = "A-new-password-9"  # noqa: S105


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _register(client, email: str) -> str:
    """A password account; returns an access token from its sign-up."""
    r = await client.post(
        "/v1/auth/register", json={"ai_agreement": True, "email": email, "password": PASSWORD}
    )
    assert r.status_code == 201, r.text
    client.cookies.clear()
    return r.json()["access_token"]


async def _login(client, email: str, password: str = PASSWORD) -> str:
    r = await client.post("/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    client.cookies.clear()
    return r.json()["access_token"]


async def _me(client, token: str) -> int:
    return (await client.get("/v1/auth/me", headers=_bearer(token))).status_code


async def _user(db_session, email: str) -> User:
    db_session.expire_all()
    return (await db_session.execute(select(User).where(User.email == email))).scalar_one()


async def _reset_token(client, db_session, email: str) -> str:
    assert (await client.post("/v1/auth/password/forgot", json={"email": email})).status_code == 202
    db_session.expire_all()
    row = (
        (
            await db_session.execute(
                select(EmailOutbox)
                .where(EmailOutbox.to_address == email, EmailOutbox.kind == "password_reset")
                .order_by(EmailOutbox.created_at.desc())
            )
        )
        .scalars()
        .first()
    )
    m = re.search(r"/reset/([A-Za-z0-9_-]+)", row.text_body or "")
    assert m
    return m.group(1)


async def test_reset_refuses_access_tokens_handed_out_before_it(client, db_session):
    email = "sv-reset@example.com"
    other_device = await _register(client, email)
    assert await _me(client, other_device) == 200
    before = (await _user(db_session, email)).session_version

    token = await _reset_token(client, db_session, email)
    r = await client.post(
        "/v1/auth/password/reset", json={"token": token, "password": NEW_PASSWORD}
    )
    assert r.status_code == 200, r.text
    client.cookies.clear()

    assert (await _user(db_session, email)).session_version == before + 1
    assert await _me(client, other_device) == 401
    # The browser that reset the password stays signed in.
    assert await _me(client, r.json()["access_token"]) == 200
    # Signing in again works as usual.
    assert await _me(client, await _login(client, email, NEW_PASSWORD)) == 200


async def test_sign_out_everywhere_refuses_every_access_token_at_once(client, db_session):
    email = "sv-all@example.com"
    phone = await _register(client, email)
    laptop = await _login(client, email)
    assert await _me(client, phone) == 200

    r = await client.post("/v1/auth/logout-all", headers=_bearer(laptop))
    assert r.status_code == 204

    assert await _me(client, phone) == 401
    assert await _me(client, laptop) == 401
    assert await _me(client, await _login(client, email)) == 200


async def test_google_claim_refuses_the_password_accounts_access_tokens(client, db_session):
    email = "sv-google@example.com"
    stranger = await _register(client, email)
    info = {"sub": "g-sv", "email": email, "email_verified": True, "name": "Owner"}

    with patch("app.routers.v1.auth.google_id_token.verify_oauth2_token", return_value=info):
        r = await client.post("/v1/auth/social/google", json={"id_token": "t"})
    assert r.status_code == 200, r.text
    client.cookies.clear()

    assert await _me(client, stranger) == 401
    assert await _me(client, r.json()["access_token"]) == 200


async def test_refresh_hands_out_tokens_at_the_current_version(client, db_session):
    email = "sv-refresh@example.com"
    r = await client.post(
        "/v1/auth/register", json={"ai_agreement": True, "email": email, "password": PASSWORD}
    )
    cookie = r.cookies["refresh_token"]
    client.cookies.clear()
    laptop = await _login(client, email)
    assert (await client.post("/v1/auth/logout-all", headers=_bearer(laptop))).status_code == 204

    # A refresh token from before is revoked; a fresh sign-in's refresh works.
    stale = await client.post("/v1/auth/refresh", headers={"Cookie": f"refresh_token={cookie}"})
    assert stale.status_code == 401
    client.cookies.clear()
    login = await client.post("/v1/auth/login", json={"email": email, "password": PASSWORD})
    fresh_cookie = login.cookies["refresh_token"]
    client.cookies.clear()
    refreshed = await client.post(
        "/v1/auth/refresh", headers={"Cookie": f"refresh_token={fresh_cookie}"}
    )
    assert refreshed.status_code == 200, refreshed.text
    assert await _me(client, refreshed.json()["access_token"]) == 200


async def test_token_without_a_version_counts_as_version_zero(client, db_session, make_user):
    """Tokens handed out before this release carry no version: they keep working until
    the account's first reset or sign-out everywhere, so the deploy signs nobody out."""
    user = await make_user()
    old_style = create_access_token(user.id)  # no session_version given: no "sv" claim
    assert await _me(client, old_style) == 200

    user.session_version = 1
    await db_session.commit()
    assert await _me(client, old_style) == 401


async def test_token_for_an_unknown_user_is_still_refused(client):
    assert await _me(client, create_access_token(uuid.uuid4())) == 401
