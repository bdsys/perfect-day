"""Integration tests: password reset (row 127).

Forgot always answers the same way, whether the address has a password account, a
Google-only account or no account. A reset link proves the address: setting a new
password signs every other session out and confirms the email.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from httpx import AsyncClient
from sqlalchemy import select, update

from app.models import EmailOutbox, EmailToken, RefreshToken, User
from tests.integration.sharing_helpers import PASSWORD

FORGOT_URL = "/v1/auth/password/forgot"
RESET_URL = "/v1/auth/password/reset"
CONFIRM_URL = "/v1/auth/email/confirm"
NEW_PASSWORD = "A-new-password-9"  # noqa: S105


async def _register(client: AsyncClient, email: str) -> str:
    """A password account; returns its refresh cookie."""
    r = await client.post(
        "/v1/auth/register", json={"ai_agreement": True, "email": email, "password": PASSWORD}
    )
    assert r.status_code == 201, r.text
    cookie = r.cookies["refresh_token"]
    client.cookies.clear()
    return cookie


async def _google_account(client: AsyncClient, email: str) -> None:
    info = {"sub": f"g-{email}", "email": email, "email_verified": True, "name": "G"}
    with patch("app.routers.v1.auth.google_id_token.verify_oauth2_token", return_value=info):
        r = await client.post("/v1/auth/social/google", json={"id_token": "x"})
    assert r.status_code == 200, r.text
    client.cookies.clear()


async def _user(db_session, email: str) -> User:
    db_session.expire_all()
    return (await db_session.execute(select(User).where(User.email == email))).scalar_one()


async def _resets(db_session, email: str) -> list[EmailOutbox]:
    db_session.expire_all()
    return list(
        (
            await db_session.execute(
                select(EmailOutbox)
                .where(EmailOutbox.to_address == email, EmailOutbox.kind == "password_reset")
                .order_by(EmailOutbox.created_at)
            )
        ).scalars()
    )


async def _forgot(client: AsyncClient, email: str):
    return await client.post(FORGOT_URL, json={"email": email})


def _reset_token(row: EmailOutbox) -> str:
    m = re.search(r"/reset/([A-Za-z0-9_-]+)", row.text_body or "")
    assert m, "no reset link in the email"
    return m.group(1)


async def _token_for(client, db_session, email: str) -> str:
    assert (await _forgot(client, email)).status_code == 202
    rows = await _resets(db_session, email)
    return _reset_token(rows[-1])


async def test_forgot_same_answer_for_all_three(client, db_session):
    await _register(client, "same-pw@example.com")
    await _google_account(client, "same-g@example.com")

    answers = [
        await _forgot(client, "same-pw@example.com"),
        await _forgot(client, "same-g@example.com"),
        await _forgot(client, "same-nobody@example.com"),
    ]

    assert {a.status_code for a in answers} == {202}
    assert answers[0].content == answers[1].content == answers[2].content
    assert answers[0].headers.get("set-cookie") is None


async def test_forgot_password_account_enqueues_reset(client, db_session):
    await _register(client, "fpw@example.com")

    r = await _forgot(client, "FPW@Example.com")  # the address in any case

    assert r.status_code == 202
    rows = await _resets(db_session, "fpw@example.com")
    assert len(rows) == 1
    assert rows[0].status == "pending"
    assert rows[0].subject == "Reset your Perfect Day password"
    assert "http://localhost:3000/reset/" in (rows[0].text_body or "")
    token = (
        await db_session.execute(
            select(EmailToken).where(
                EmailToken.user_id == rows[0].user_id, EmailToken.purpose == "reset"
            )
        )
    ).scalar_one()
    assert token.used_at is None


async def test_forgot_google_only_enqueues_google_email(client, db_session):
    await _google_account(client, "fg@example.com")

    r = await _forgot(client, "fg@example.com")

    assert r.status_code == 202
    rows = await _resets(db_session, "fg@example.com")
    assert len(rows) == 1
    assert rows[0].subject == "Signing in to Perfect Day"
    assert "/reset/" not in (rows[0].text_body or "")
    assert "http://localhost:3000/login" in (rows[0].text_body or "")
    # No reset token exists for an account without a password.
    assert (await db_session.execute(select(EmailToken))).scalars().all() == []


async def test_forgot_unknown_enqueues_nothing(client, db_session):
    r = await _forgot(client, "nobody-here@example.com")

    assert r.status_code == 202
    assert (await db_session.execute(select(EmailOutbox))).scalars().all() == []
    assert (await db_session.execute(select(EmailToken))).scalars().all() == []


async def test_forgot_pending_deletion_sends_no_reset(client, db_session):
    """It gets the restore link instead (test_forgot_while_deleted.py); this address was
    never confirmed, so not even that."""
    await _register(client, "fdel@example.com")
    now = datetime.now(tz=UTC)
    await db_session.execute(
        update(User)
        .where(User.email == "fdel@example.com")
        .values(deleted_at=now, hard_delete_after=now + timedelta(days=7))
    )
    await db_session.commit()

    r = await _forgot(client, "fdel@example.com")

    assert r.status_code == 202
    assert await _resets(db_session, "fdel@example.com") == []
    kinds = (await db_session.execute(select(EmailOutbox.kind))).scalars().all()
    assert kinds == ["confirm_email"]


async def test_forgot_blocked_or_admin_enqueues_nothing(client, db_session):
    await _register(client, "fblock@example.com")
    await _register(client, "fadmin@example.com")
    await db_session.execute(
        update(User)
        .where(User.email == "fblock@example.com")
        .values(deleted_at=datetime.now(tz=UTC))  # admin CLI block: no deadline
    )
    await db_session.execute(
        update(User).where(User.email == "fadmin@example.com").values(is_admin=True)
    )
    await db_session.commit()

    assert (await _forgot(client, "fblock@example.com")).status_code == 202
    assert (await _forgot(client, "fadmin@example.com")).status_code == 202
    assert await _resets(db_session, "fblock@example.com") == []
    assert await _resets(db_session, "fadmin@example.com") == []


async def test_reset_limit_three_an_hour(client, db_session):
    await _register(client, "flimit@example.com")

    answers = [await _forgot(client, "flimit@example.com") for _ in range(4)]

    assert [a.status_code for a in answers] == [202] * 4
    assert len({a.content for a in answers}) == 1
    assert len(await _resets(db_session, "flimit@example.com")) == 3

    # An hour on, there is room again.
    await db_session.execute(
        update(EmailOutbox).values(created_at=datetime.now(tz=UTC) - timedelta(minutes=61))
    )
    await db_session.commit()
    await _forgot(client, "flimit@example.com")
    assert len(await _resets(db_session, "flimit@example.com")) == 4


async def test_reset_sets_password_revokes_sessions_and_confirms(client, db_session):
    email = "rset@example.com"
    signup_cookie = await _register(client, email)
    login = await client.post("/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert login.status_code == 200
    client.cookies.clear()
    before = await _user(db_session, email)
    assert before.email_verified_at is None
    user_id = before.id
    old_rt_ids = set(
        (
            await db_session.execute(
                select(RefreshToken.id).where(RefreshToken.user_id == user_id)
            )
        ).scalars()
    )
    assert len(old_rt_ids) == 2
    token = await _token_for(client, db_session, email)

    r = await client.post(RESET_URL, json={"token": token, "password": NEW_PASSWORD})

    assert r.status_code == 200, r.text
    assert r.json()["access_token"]
    assert "refresh_token" in r.cookies
    me = await client.get(
        "/v1/auth/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"}
    )
    assert me.json()["id"] == str(user_id)
    assert me.json()["email_verified"] is True

    after = await _user(db_session, email)
    assert after.email_verified_at is not None
    rts = list(
        (
            await db_session.execute(select(RefreshToken).where(RefreshToken.user_id == after.id))
        ).scalars()
    )
    assert all(t.revoked_at is not None for t in rts if t.id in old_rt_ids)
    assert [t.revoked_at for t in rts if t.id not in old_rt_ids] == [None]
    # The sign-up confirm link is void too: the reset already confirmed the address.
    email_tokens = list(
        (await db_session.execute(select(EmailToken).where(EmailToken.user_id == after.id)))
        .scalars()
        .all()
    )
    assert {t.purpose for t in email_tokens} == {"confirm", "reset"}
    assert all(t.used_at is not None for t in email_tokens)

    client.cookies.clear()
    stale = await client.post(
        "/v1/auth/refresh", headers={"Cookie": f"refresh_token={signup_cookie}"}
    )
    assert stale.status_code == 401
    client.cookies.clear()
    old = await client.post("/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert old.status_code == 401
    client.cookies.clear()
    new = await client.post("/v1/auth/login", json={"email": email, "password": NEW_PASSWORD})
    assert new.status_code == 200
    client.cookies.clear()

    again = await client.post(RESET_URL, json={"token": token, "password": "Another-pass-1"})
    assert again.status_code == 400
    assert again.json()["detail"] == {"code": "token_invalid"}


async def test_reset_password_rules_match_sign_up(client, db_session):
    await _register(client, "rrule@example.com")
    token = await _token_for(client, db_session, "rrule@example.com")

    short = await client.post(RESET_URL, json={"token": token, "password": "short"})

    assert short.status_code == 422
    # The refused attempt did not use the link up.
    ok = await client.post(RESET_URL, json={"token": token, "password": NEW_PASSWORD})
    assert ok.status_code == 200


async def test_reset_unknown_token_is_400(client):
    r = await client.post(RESET_URL, json={"token": "nope", "password": NEW_PASSWORD})
    assert r.status_code == 400
    assert r.json()["detail"] == {"code": "token_invalid"}


async def test_reset_link_expires_after_an_hour(client, db_session):
    email = "rexp@example.com"
    await _register(client, email)
    token = await _token_for(client, db_session, email)
    row = (
        await db_session.execute(select(EmailToken).where(EmailToken.purpose == "reset"))
    ).scalar_one()
    lifetime = row.expires_at - row.created_at
    assert timedelta(minutes=59) <= lifetime <= timedelta(minutes=61)

    await db_session.execute(
        update(EmailToken)
        .where(EmailToken.id == row.id)
        .values(expires_at=datetime.now(tz=UTC) - timedelta(seconds=1))
    )
    await db_session.commit()

    r = await client.post(RESET_URL, json={"token": token, "password": NEW_PASSWORD})
    assert r.status_code == 400
    assert r.json()["detail"] == {"code": "token_invalid"}
    assert (await _user(db_session, email)).email_verified_at is None


async def test_reset_token_cannot_confirm(client, db_session):
    email = "rpurp@example.com"
    await _register(client, email)
    token = await _token_for(client, db_session, email)

    r = await client.post(CONFIRM_URL, json={"token": token})

    assert r.status_code == 400
    assert r.json()["detail"] == {"code": "token_invalid"}
    assert (await _user(db_session, email)).email_verified_at is None
    # Still a working reset link.
    ok = await client.post(RESET_URL, json={"token": token, "password": NEW_PASSWORD})
    assert ok.status_code == 200


async def test_new_reset_link_replaces_old(client, db_session):
    email = "rnew@example.com"
    await _register(client, email)
    first = await _token_for(client, db_session, email)
    second = await _token_for(client, db_session, email)

    old = await client.post(RESET_URL, json={"token": first, "password": NEW_PASSWORD})
    assert old.status_code == 400
    ok = await client.post(RESET_URL, json={"token": second, "password": NEW_PASSWORD})
    assert ok.status_code == 200


async def test_reset_refused_once_account_pending_deletion(client, db_session):
    email = "rdel@example.com"
    await _register(client, email)
    token = await _token_for(client, db_session, email)
    now = datetime.now(tz=UTC)
    await db_session.execute(
        update(User)
        .where(User.email == email)
        .values(deleted_at=now, hard_delete_after=now + timedelta(days=7))
    )
    await db_session.commit()

    r = await client.post(RESET_URL, json={"token": token, "password": NEW_PASSWORD})

    assert r.status_code == 400
    assert r.json()["detail"] == {"code": "token_invalid"}
    client.cookies.clear()
    still = await client.post("/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert still.status_code == 200
