"""Integration tests: confirm your email (row 127)."""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text, update

from app.core.database import get_session_factory
from app.models import EmailOutbox, EmailToken, User
from app.services.email.tokens import consume_token, issue_token

REG_URL = "/v1/auth/register"
ME_URL = "/v1/auth/me"
CONFIRM_URL = "/v1/auth/email/confirm"
SEND_URL = "/v1/auth/email/confirm/send"


async def _register(client: AsyncClient, email: str) -> dict[str, str]:
    r = await client.post(
        REG_URL, json={"ai_agreement": True, "email": email, "password": "Password1!"}
    )
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _outbox(db_session, email: str) -> list[EmailOutbox]:
    db_session.expire_all()
    return list(
        (
            await db_session.execute(
                select(EmailOutbox)
                .where(EmailOutbox.to_address == email, EmailOutbox.kind == "confirm_email")
                .order_by(EmailOutbox.created_at)
            )
        ).scalars()
    )


def _token_from(row: EmailOutbox) -> str:
    m = re.search(r"/confirm/([A-Za-z0-9_-]+)", row.text_body or "")
    assert m
    return m.group(1)


async def test_register_enqueues_confirm_email(client, db_session):
    await _register(client, "conf1@example.com")
    rows = await _outbox(db_session, "conf1@example.com")
    assert len(rows) == 1
    assert "/confirm/" in (rows[0].text_body or "")
    assert rows[0].status == "pending"


async def test_confirm_sets_email_verified(client, db_session):
    headers = await _register(client, "conf2@example.com")
    assert (await client.get(ME_URL, headers=headers)).json()["email_verified"] is False
    token = _token_from((await _outbox(db_session, "conf2@example.com"))[0])
    r = await client.post(CONFIRM_URL, json={"token": token})  # signed out
    assert r.status_code == 200
    assert r.json() == {"email_verified": True}
    assert (await client.get(ME_URL, headers=headers)).json()["email_verified"] is True
    again = await client.post(CONFIRM_URL, json={"token": token})
    assert again.status_code == 400
    assert again.json()["detail"] == {"code": "token_invalid"}


async def test_unknown_token_is_400(client):
    r = await client.post(CONFIRM_URL, json={"token": "nope"})
    assert r.status_code == 400
    assert r.json()["detail"] == {"code": "token_invalid"}


async def test_confirm_token_expires_after_7_days(client, db_session):
    await _register(client, "conf3@example.com")
    token = _token_from((await _outbox(db_session, "conf3@example.com"))[0])
    row = (await db_session.execute(select(EmailToken))).scalar_one()
    expires = row.expires_at
    assert expires - row.created_at >= timedelta(days=7) - timedelta(minutes=1)
    async with get_session_factory()() as s:
        assert await consume_token(s, token, "confirm", expires + timedelta(seconds=1)) is None
        assert await consume_token(s, token, "confirm", expires - timedelta(seconds=1)) is not None


async def test_token_wrong_purpose_is_refused(client, db_session):
    await _register(client, "conf3b@example.com")
    token = _token_from((await _outbox(db_session, "conf3b@example.com"))[0])
    async with get_session_factory()() as s:
        assert await consume_token(s, token, "reset", datetime.now(tz=UTC)) is None


async def test_token_consumed_once_under_race(client, db_session):
    await _register(client, "conf4@example.com")
    token = _token_from((await _outbox(db_session, "conf4@example.com"))[0])
    now = datetime.now(tz=UTC)

    async def attempt() -> User | None:
        async with get_session_factory()() as s:
            user = await consume_token(s, token, "confirm", now)
            await asyncio.sleep(0.2)  # hold the row lock a moment
            await s.commit()
            return user

    results = await asyncio.gather(attempt(), attempt())
    assert sum(r is not None for r in results) == 1


async def test_new_link_replaces_old(client, db_session):
    headers = await _register(client, "conf5@example.com")
    old = _token_from((await _outbox(db_session, "conf5@example.com"))[0])
    # Age the sign-up mail past the one-a-minute limit.
    await db_session.execute(
        update(EmailOutbox).values(created_at=datetime.now(tz=UTC) - timedelta(minutes=5))
    )
    await db_session.commit()
    assert (await client.post(SEND_URL, headers=headers)).status_code == 202
    rows = await _outbox(db_session, "conf5@example.com")
    assert len(rows) == 2
    new = _token_from(rows[1])
    assert (await client.post(CONFIRM_URL, json={"token": old})).status_code == 400
    assert (await client.post(CONFIRM_URL, json={"token": new})).status_code == 200


async def test_send_again_limited_per_minute_and_day(client, db_session):
    headers = await _register(client, "conf6@example.com")
    r = await client.post(SEND_URL, headers=headers)  # 2nd within a minute
    assert r.status_code == 429
    assert r.json()["detail"] == {"code": "confirm_send_limit"}

    # Sign-up mail plus 4 more, all older than a minute: 5 in the day.
    old = datetime.now(tz=UTC) - timedelta(hours=1)
    await db_session.execute(update(EmailOutbox).values(created_at=old))
    user = (
        await db_session.execute(select(User).where(User.email == "conf6@example.com"))
    ).scalar_one()
    for _ in range(4):
        await db_session.execute(
            text(
                "INSERT INTO email_outbox (id, user_id, to_address, kind, subject, created_at) "
                "VALUES (gen_random_uuid(), :u, 'conf6@example.com', 'confirm_email', 's', :c)"
            ),
            {"u": user.id, "c": old},
        )
    await db_session.commit()
    r = await client.post(SEND_URL, headers=headers)  # would be the 6th
    assert r.status_code == 429
    assert r.json()["detail"] == {"code": "confirm_send_limit"}


async def test_send_when_confirmed_is_409(client, db_session):
    headers = await _register(client, "conf7@example.com")
    token = _token_from((await _outbox(db_session, "conf7@example.com"))[0])
    await client.post(CONFIRM_URL, json={"token": token})
    r = await client.post(SEND_URL, headers=headers)
    assert r.status_code == 409
    assert r.json()["detail"] == {"code": "already_confirmed"}


async def test_google_signup_needs_no_confirm(client, db_session):
    info = {"sub": "g-123", "email": "gsign@example.com", "email_verified": True, "name": "G"}
    with patch("app.routers.v1.auth.google_id_token.verify_oauth2_token", return_value=info):
        r = await client.post("/v1/auth/social/google", json={"id_token": "x"})
    assert r.status_code == 200, r.text
    assert await _outbox(db_session, "gsign@example.com") == []
    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await client.get(ME_URL, headers=headers)).json()["email_verified"] is True


async def test_me_reports_email_verified(client):
    headers = await _register(client, "conf8@example.com")
    me = (await client.get(ME_URL, headers=headers)).json()
    assert me["email_verified"] is False
    assert me["email_verified_at"] is None


async def test_issue_token_marks_older_used(client, db_session):
    await _register(client, "conf9@example.com")
    user = (
        await db_session.execute(select(User).where(User.email == "conf9@example.com"))
    ).scalar_one()
    now = datetime.now(tz=UTC)
    await issue_token(db_session, user, "confirm", now)
    await db_session.commit()
    rows = list((await db_session.execute(select(EmailToken))).scalars())
    assert sorted(r.used_at is None for r in rows) == [False, True]



async def test_send_again_carries_invite_next(client, db_session):
    """Ruling R14: the link brings an invitee back to the invite after confirming."""
    headers = await _register(client, "conf10@example.com")
    await db_session.execute(
        update(EmailOutbox).values(created_at=datetime.now(tz=UTC) - timedelta(minutes=5))
    )
    await db_session.commit()

    r = await client.post(SEND_URL, headers=headers, json={"next": "/invite/Ab_c-9"})

    assert r.status_code == 202
    rows = await _outbox(db_session, "conf10@example.com")
    body = rows[-1].text_body or ""
    assert re.search(r"/confirm/[A-Za-z0-9_-]+\?next=%2Finvite%2FAb_c-9\n", body), body
    assert "?next=%2Finvite%2FAb_c-9" in (rows[-1].html_body or "")
    token = _token_from(rows[-1])
    assert (await client.post(CONFIRM_URL, json={"token": token})).status_code == 200


@pytest.mark.parametrize(
    "bad",
    [
        "https://evil.example/invite/abc",
        "//evil.example/invite/abc",
        "/invite/abc/../../diaries",
        "/invite/abc?x=1",
        "/invite/abc\n",
        "/invite/",
        "/diaries",
    ],
)
async def test_send_again_ignores_other_next(client, db_session, bad):
    headers = await _register(client, "conf11@example.com")
    await db_session.execute(
        update(EmailOutbox).values(created_at=datetime.now(tz=UTC) - timedelta(minutes=5))
    )
    await db_session.commit()

    r = await client.post(SEND_URL, headers=headers, json={"next": bad})

    assert r.status_code == 202
    rows = await _outbox(db_session, "conf11@example.com")
    assert len(rows) == 2
    assert "next=" not in (rows[-1].text_body or "")
    assert "next=" not in (rows[-1].html_body or "")


async def test_register_carries_invite_next(client, db_session):
    """Ruling R19: signing up from an invite, the sign-up email's link comes back to it."""
    r = await client.post(
        REG_URL,
        json={
            "ai_agreement": True,
            "email": "conf12@example.com",
            "password": "Password1!",
            "next": "/invite/Ab_c-9",
        },
    )
    assert r.status_code == 201, r.text
    rows = await _outbox(db_session, "conf12@example.com")
    assert len(rows) == 1
    body = rows[0].text_body or ""
    assert re.search(r"/confirm/[A-Za-z0-9_-]+\?next=%2Finvite%2FAb_c-9\n", body), body
    assert "?next=%2Finvite%2FAb_c-9" in (rows[0].html_body or "")


@pytest.mark.parametrize(
    "bad",
    [
        "https://evil.example/invite/abc",
        "//evil.example/invite/abc",
        "/invite/abc/../../diaries",
        "/invite/abc?x=1",
        "/invite/abc\n",
        "/invite/",
        "/diaries",
    ],
)
async def test_register_ignores_other_next(client, db_session, bad):
    r = await client.post(
        REG_URL,
        json={
            "ai_agreement": True,
            "email": "conf13@example.com",
            "password": "Password1!",
            "next": bad,
        },
    )
    assert r.status_code == 201, r.text
    rows = await _outbox(db_session, "conf13@example.com")
    assert len(rows) == 1
    assert "/confirm/" in (rows[0].text_body or "")
    assert "next=" not in (rows[0].text_body or "")
    assert "next=" not in (rows[0].html_body or "")
