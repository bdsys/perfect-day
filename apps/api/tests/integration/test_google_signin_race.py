"""Two Google sign-ins at once for one person (a double tap, two tabs) both sign in."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

from sqlalchemy import select

from app.models import SocialIdentity, User
from tests.integration.race_helpers import blocked_or_done, paused_before_commit

GOOGLE = "/v1/auth/social/google"
PASSWORD = "Password1!"  # noqa: S105


async def _two_at_once(client, db_engine, info: dict) -> list:
    with patch("app.routers.v1.auth.google_id_token.verify_oauth2_token", return_value=info):
        async with paused_before_commit(client, GOOGLE) as pause:
            first = asyncio.create_task(client.post(GOOGLE, json={"id_token": "t"}))
            await pause.wait_reached()
            second = asyncio.create_task(client.post(GOOGLE, json={"id_token": "t"}))
            await blocked_or_done(db_engine, second)
            pause.go.set()
            answers = await asyncio.gather(first, second, return_exceptions=True)
    client.cookies.clear()
    # The test client raises what a real client gets as a 500.
    assert [a for a in answers if isinstance(a, BaseException)] == []
    return answers


async def _assert_both_signed_in(client, db_session, answers, email: str) -> None:
    assert [r.status_code for r in answers] == [200, 200], [r.text for r in answers]
    db_session.expire_all()
    user = (await db_session.execute(select(User).where(User.email == email))).scalar_one()
    owners = (await db_session.execute(select(SocialIdentity.user_id))).scalars().all()
    assert owners == [user.id]
    for r in answers:
        me = await client.get(
            "/v1/auth/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"}
        )
        assert me.status_code == 200, me.text
        assert me.json()["id"] == str(user.id)


async def test_first_sign_in_twice_at_once_makes_one_account(client, db_session, db_engine):
    email = "google-twice@example.com"
    info = {"sub": "g-twice", "email": email, "email_verified": True, "name": "Pat"}
    answers = await _two_at_once(client, db_engine, info)
    await _assert_both_signed_in(client, db_session, answers, email)


async def test_takeover_twice_at_once_signs_both_in(client, db_session, db_engine):
    email = "google-takeover-twice@example.com"
    r = await client.post(
        "/v1/auth/register", json={"ai_agreement": True, "email": email, "password": PASSWORD}
    )
    assert r.status_code == 201, r.text
    client.cookies.clear()
    info = {"sub": "g-takeover-twice", "email": email, "email_verified": True}
    answers = await _two_at_once(client, db_engine, info)
    await _assert_both_signed_in(client, db_session, answers, email)
