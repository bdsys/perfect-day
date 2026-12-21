"""A Google sign-in takes over an unconfirmed password account with its address (rows 98, 127).

Google has proved the address; the password account never did. So the person signing
in with Google gets the account: its password goes, every session is signed out, and
any link a stranger asked for stops working. A confirmed password account keeps
today's 409 `link_required`.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

from sqlalchemy import select, update

from app.models import EmailToken, RefreshToken, SocialIdentity, User
from app.services.email.tokens import issue_token
from tests.integration.sharing_helpers import PASSWORD

GOOGLE_URL = "/v1/auth/social/google"


async def _register(client, email: str) -> tuple[dict[str, str], str]:
    r = await client.post(
        "/v1/auth/register", json={"ai_agreement": True, "email": email, "password": PASSWORD}
    )
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}, r.cookies["refresh_token"]


async def _google(client, info: dict):
    with patch("app.routers.v1.auth.google_id_token.verify_oauth2_token", return_value=info):
        return await client.post(GOOGLE_URL, json={"id_token": "t"})


async def _user(db_session, email: str) -> User:
    db_session.expire_all()
    return (await db_session.execute(select(User).where(User.email == email))).scalar_one()


async def test_google_signin_takes_over_unconfirmed_password_account(client, db_session):
    email = "take1@example.com"
    _, stranger_cookie = await _register(client, email)
    client.cookies.clear()
    login = await client.post("/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert login.status_code == 200, login.text
    before = await _user(db_session, email)
    # The stranger also asked for a reset link; it must not survive the takeover.
    await issue_token(db_session, before, "reset", datetime.now(tz=UTC))
    await db_session.commit()
    old_rt_ids = set(
        (
            await db_session.execute(
                select(RefreshToken.id).where(RefreshToken.user_id == before.id)
            )
        ).scalars()
    )
    assert len(old_rt_ids) == 2

    client.cookies.clear()
    r = await _google(
        client, {"sub": "g-take1", "email": email, "email_verified": True, "name": "Mom"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["access_token"]
    assert "refresh_token" in r.cookies
    me = await client.get(
        "/v1/auth/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"}
    )
    assert me.json()["id"] == str(before.id)
    assert me.json()["email_verified"] is True

    after = await _user(db_session, email)
    assert after.id == before.id
    assert after.password_hash is None
    assert after.email_verified_at is not None
    tokens = list(
        (
            await db_session.execute(select(RefreshToken).where(RefreshToken.user_id == after.id))
        ).scalars()
    )
    assert all(t.revoked_at is not None for t in tokens if t.id in old_rt_ids)
    assert [t.revoked_at for t in tokens if t.id not in old_rt_ids] == [None]
    ident = (
        await db_session.execute(select(SocialIdentity).where(SocialIdentity.user_id == after.id))
    ).scalar_one()
    assert (ident.provider, ident.provider_user_id) == ("google", "g-take1")
    email_tokens = list(
        (
            await db_session.execute(select(EmailToken).where(EmailToken.user_id == after.id))
        ).scalars()
    )
    assert {t.purpose for t in email_tokens} == {"confirm", "reset"}
    assert all(t.used_at is not None for t in email_tokens)

    # The stranger's password and session no longer work.
    client.cookies.clear()
    bad = await client.post("/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert bad.status_code == 401
    client.cookies.clear()
    stale = await client.post(
        "/v1/auth/refresh", headers={"Cookie": f"refresh_token={stranger_cookie}"}
    )
    assert stale.status_code == 401
    # The next Google sign-in finds the identity.
    client.cookies.clear()
    again = await _google(client, {"sub": "g-take1", "email": email, "email_verified": True})
    assert again.status_code == 200, again.text


async def test_google_signin_with_confirmed_password_account_still_link_required(
    client, db_session
):
    email = "take2@example.com"
    await _register(client, email)
    await db_session.execute(
        update(User).where(User.email == email).values(email_verified_at=datetime.now(tz=UTC))
    )
    await db_session.commit()
    client.cookies.clear()
    r = await _google(client, {"sub": "g-take2", "email": email, "email_verified": True})
    assert r.status_code == 409
    assert r.json()["error"]["message"] == "link_required"
    user = await _user(db_session, email)
    assert user.password_hash is not None
    assert (await db_session.execute(select(SocialIdentity))).scalars().all() == []
    live = (
        await db_session.execute(
            select(RefreshToken).where(
                RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None)
            )
        )
    ).scalars().all()
    assert len(live) == 1


async def test_google_unverified_email_never_takes_over(client, db_session):
    email = "take3@example.com"
    await _register(client, email)
    client.cookies.clear()
    r = await _google(client, {"sub": "g-take3", "email": email, "email_verified": False})
    assert r.status_code == 409
    assert r.json()["error"]["message"] == "link_required"
    user = await _user(db_session, email)
    assert user.password_hash is not None
    assert user.email_verified_at is None
    assert (await db_session.execute(select(SocialIdentity))).scalars().all() == []


async def test_google_never_takes_over_an_admin_account(client, db_session):
    email = "take4@example.com"
    await _register(client, email)
    await db_session.execute(update(User).where(User.email == email).values(is_admin=True))
    await db_session.commit()
    client.cookies.clear()
    r = await _google(client, {"sub": "g-take4", "email": email, "email_verified": True})
    assert r.status_code == 409
    assert r.json()["error"]["message"] == "link_required"
    user = await _user(db_session, email)
    assert user.password_hash is not None
    assert (await db_session.execute(select(SocialIdentity))).scalars().all() == []


async def test_google_never_takes_over_a_blocked_account(client, db_session):
    """R10: an account the admin blocked (deleted_at, no deadline) keeps link_required,
    so a Google sign-in cannot bring it back."""
    email = "take5@example.com"
    await _register(client, email)
    await db_session.execute(
        update(User)
        .where(User.email == email)
        .values(deleted_at=datetime.now(tz=UTC), hard_delete_after=None)
    )
    await db_session.commit()
    client.cookies.clear()
    r = await _google(client, {"sub": "g-take5", "email": email, "email_verified": True})
    assert r.status_code == 409
    assert r.json()["error"]["message"] == "link_required"
    user = await _user(db_session, email)
    assert user.password_hash is not None
    assert user.email_verified_at is None
    assert user.deleted_at is not None
    assert (await db_session.execute(select(SocialIdentity))).scalars().all() == []
