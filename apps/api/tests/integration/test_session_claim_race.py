"""No session survives a password reset, a Google takeover or "Sign out of all devices",
however closely a sign-in or a token refresh crosses it.

Each of these locks the user row, so one waits for the other. Each test holds one request
just before its commit, starts the other, and then lets the first finish.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.models import RefreshToken, User
from app.services.email.tokens import issue_token
from tests.integration.race_helpers import blocked_or_done, paused_before_commit

PASSWORD = "Password1!"  # noqa: S105
LOGIN = "/v1/auth/login"
REFRESH = "/v1/auth/refresh"
CLAIM_PATHS = {
    "reset": "/v1/auth/password/reset",
    "google": "/v1/auth/social/google",
    "logout_all": "/v1/auth/logout-all",
}


async def _register(client, email: str) -> tuple[str, str]:
    """(access token, refresh cookie) of an unconfirmed password account."""
    r = await client.post(
        "/v1/auth/register", json={"ai_agreement": True, "email": email, "password": PASSWORD}
    )
    assert r.status_code == 201, r.text
    client.cookies.clear()
    return r.json()["access_token"], r.cookies["refresh_token"]


async def _reset_token(db_session, email: str) -> str:
    user = (await db_session.execute(select(User).where(User.email == email))).scalar_one()
    raw = await issue_token(db_session, user, "reset", datetime.now(tz=UTC))
    await db_session.commit()
    return raw


async def _claim(client, kind: str, *, email: str, access: str, token: str):
    path = CLAIM_PATHS[kind]
    if kind == "reset":
        return await client.post(path, json={"token": token, "password": "A-new-password-9"})
    if kind == "google":
        info = {"sub": f"g-{email}", "email": email, "email_verified": True}
        with patch("app.routers.v1.auth.google_id_token.verify_oauth2_token", return_value=info):
            return await client.post(path, json={"id_token": "t"})
    return await client.post(path, headers={"Authorization": f"Bearer {access}"})


def _login(client, email: str):
    return client.post(LOGIN, json={"email": email, "password": PASSWORD})


def _refresh(client, cookie: str):
    # The cookie is Secure, so the http:// client never sends it itself.
    return client.post(REFRESH, headers={"Cookie": f"refresh_token={cookie}"})


async def _setup(client, db_session, kind: str, name: str) -> tuple[str, str, dict]:
    email = f"{name}-{kind.replace('_', '-')}@example.com"
    access, cookie = await _register(client, email)
    token = await _reset_token(db_session, email)
    return email, cookie, {"email": email, "access": access, "token": token}


@pytest.mark.parametrize("kind", ["reset", "google"])
async def test_sign_in_with_the_old_password_during_a_claim_is_refused(
    client, db_session, db_engine, kind
):
    """The claim has done its work but not saved it: the old password still looks right."""
    email, _, how = await _setup(client, db_session, kind, "late-login")
    async with paused_before_commit(client, CLAIM_PATHS[kind]) as pause:
        claim = asyncio.create_task(_claim(client, kind, **how))
        await pause.wait_reached()
        login = asyncio.create_task(_login(client, email))
        await blocked_or_done(db_engine, login)
        pause.go.set()
        claimed, signed_in = await asyncio.gather(claim, login)
    client.cookies.clear()

    assert claimed.status_code == 200, claimed.text
    if signed_in.status_code == 200:
        # What the defect gave away: a session that outlives the claim.
        r = await _refresh(client, signed_in.cookies["refresh_token"])
        assert r.status_code == 401, "a session from the old password still refreshes"
    assert signed_in.status_code == 401, signed_in.text


@pytest.mark.parametrize("kind", ["reset", "google"])
async def test_sign_in_just_before_a_claim_is_signed_out_by_it(client, db_session, db_engine, kind):
    """The sign-in is not saved yet when the claim signs every session out."""
    email, _, how = await _setup(client, db_session, kind, "early-login")
    async with paused_before_commit(client, LOGIN) as pause:
        login = asyncio.create_task(_login(client, email))
        await pause.wait_reached()
        claim = asyncio.create_task(_claim(client, kind, **how))
        await blocked_or_done(db_engine, claim)
        pause.go.set()
        signed_in, claimed = await asyncio.gather(login, claim)
    client.cookies.clear()

    assert signed_in.status_code == 200, signed_in.text
    assert claimed.status_code == 200, claimed.text
    r = await _refresh(client, signed_in.cookies["refresh_token"])
    assert r.status_code == 401, "the earlier sign-in survived the claim"


@pytest.mark.parametrize("kind", ["reset", "google", "logout_all"])
async def test_refresh_during_a_claim_leaves_no_live_token(client, db_session, db_engine, kind):
    """A refresh in flight hands out a successor token the claim must also end."""
    email, cookie, how = await _setup(client, db_session, kind, "refresh")
    async with paused_before_commit(client, REFRESH) as pause:
        refresh = asyncio.create_task(_refresh(client, cookie))
        await pause.wait_reached()
        claim = asyncio.create_task(_claim(client, kind, **how))
        await blocked_or_done(db_engine, claim)
        pause.go.set()
        refreshed, claimed = await asyncio.gather(refresh, claim)
    client.cookies.clear()

    assert refreshed.status_code == 200, refreshed.text
    assert claimed.status_code in (200, 204), claimed.text
    r = await _refresh(client, refreshed.cookies["refresh_token"])
    assert r.status_code == 401, "the refreshed session survived the claim"

    db_session.expire_all()
    user = (await db_session.execute(select(User).where(User.email == email))).scalar_one()
    live = (
        await db_session.execute(
            select(RefreshToken.id).where(
                RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None)
            )
        )
    ).all()
    # Only the session the claim itself handed out.
    assert len(live) == (0 if kind == "logout_all" else 1)
