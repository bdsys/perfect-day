"""Families message the developers (tracker row 111)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text

from app.models import DeveloperMessage

URL = "/v1/developer-messages"


async def _signed_in(client, email: str) -> tuple[dict, str]:
    r = await client.post(
        "/v1/auth/register", json={"ai_agreement": True, "email": email, "password": "Password1!"}
    )
    assert r.status_code in (200, 201), r.text
    me = await client.get(
        "/v1/auth/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"}
    )
    return {"Authorization": f"Bearer {r.json()['access_token']}"}, me.json()["id"]


async def _rows(db_session) -> list[DeveloperMessage]:
    db_session.expire_all()
    return list((await db_session.execute(select(DeveloperMessage))).scalars())


async def test_signed_in_user_sends_a_message(client, db_session):
    auth, user_id = await _signed_in(client, "dm-send@example.com")

    r = await client.post(
        URL, json={"body": "  Hello there\n", "callback_email": "me@example.org"}, headers=auth
    )

    assert r.status_code == 201, r.text
    assert set(r.json()) == {"id", "created_at"}
    [row] = await _rows(db_session)
    assert str(row.user_id) == user_id
    assert row.body == "Hello there"
    assert row.callback_email == "me@example.org"
    assert row.done_at is None


async def test_signed_out_is_refused(client, db_session):
    r = await client.post(URL, json={"body": "Hi", "callback_email": "me@example.org"})
    assert r.status_code == 401
    assert await _rows(db_session) == []


async def test_whitespace_only_message_is_refused(client, db_session):
    auth, _ = await _signed_in(client, "dm-blank@example.com")
    r = await client.post(
        URL, json={"body": "   \n", "callback_email": "me@example.org"}, headers=auth
    )
    assert r.status_code == 422
    assert await _rows(db_session) == []


async def test_too_long_message_is_refused(client, db_session):
    auth, _ = await _signed_in(client, "dm-long@example.com")
    too_long = await client.post(
        URL, json={"body": "x" * 5001, "callback_email": "me@example.org"}, headers=auth
    )
    just_right = await client.post(
        URL, json={"body": "x" * 5000, "callback_email": "me@example.org"}, headers=auth
    )
    assert too_long.status_code == 422
    assert just_right.status_code == 201


async def test_bad_callback_email_is_refused(client, db_session):
    auth, _ = await _signed_in(client, "dm-email@example.com")
    r = await client.post(URL, json={"body": "Hi", "callback_email": "not-an-email"}, headers=auth)
    assert r.status_code == 422
    assert await _rows(db_session) == []


async def test_fourth_message_in_a_day_is_refused(client, db_session):
    auth, user_id = await _signed_in(client, "dm-limit@example.com")
    old = DeveloperMessage(
        id=uuid.uuid4(), user_id=uuid.UUID(user_id), callback_email="me@example.org",
        body="yesterday", created_at=datetime.now(UTC) - timedelta(hours=25),
    )  # fmt: skip
    db_session.add(old)
    await db_session.commit()

    for n in range(3):
        r = await client.post(
            URL, json={"body": f"m{n}", "callback_email": "me@example.org"}, headers=auth
        )
        assert r.status_code == 201, r.text
    fourth = await client.post(
        URL, json={"body": "m4", "callback_email": "me@example.org"}, headers=auth
    )

    assert fourth.status_code == 429
    assert fourth.json()["detail"]["code"] == "too_many_messages"
    assert len(await _rows(db_session)) == 4  # yesterday's plus today's three


async def test_messages_sent_at_once_cannot_pass_the_limit(client, db_session):
    auth, _ = await _signed_in(client, "dm-parallel@example.com")
    body = {"body": "hi", "callback_email": "me@example.org"}

    sent = await asyncio.gather(*(client.post(URL, json=body, headers=auth) for _ in range(8)))

    assert sorted(r.status_code for r in sent) == [201] * 3 + [429] * 5
    assert len(await _rows(db_session)) == 3


async def test_the_limit_is_per_account(client, db_session):
    a, _ = await _signed_in(client, "dm-a@example.com")
    b, _ = await _signed_in(client, "dm-b@example.com")
    for _ in range(3):
        await client.post(URL, json={"body": "a", "callback_email": "a@example.org"}, headers=a)
    r = await client.post(URL, json={"body": "b", "callback_email": "b@example.org"}, headers=b)
    assert r.status_code == 201


async def test_messages_go_with_the_account(client, db_session):
    auth, user_id = await _signed_in(client, "dm-gone@example.com")
    await client.post(URL, json={"body": "bye", "callback_email": "me@example.org"}, headers=auth)

    await db_session.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})
    await db_session.commit()

    count = (
        await db_session.execute(select(func.count()).select_from(DeveloperMessage))
    ).scalar_one()
    assert count == 0


async def test_message_text_is_not_logged(client, db_session, capsys):
    auth, _ = await _signed_in(client, "dm-log@example.com")
    capsys.readouterr()

    r = await client.post(
        URL,
        json={"body": "SECRET-MSG-TEXT", "callback_email": "secret-cb@example.org"},
        headers=auth | {"User-Agent": "SECRET-BROWSER", "CF-IPCountry": "ZQ"},
    )

    assert r.status_code == 201
    out = capsys.readouterr()
    assert "SECRET-MSG-TEXT" not in out.out + out.err
    assert "secret-cb@example.org" not in out.out + out.err
    [line] = [x for x in (out.out + out.err).splitlines() if "developer_message_received" in x]
    for private in ("SECRET-BROWSER", "ZQ", "127.0.0.1"):  # row 123
        assert private not in line
    assert "developer_message_received" in out.out + out.err


# --- Row 123: the IP, country and browser are saved with the message ---


async def _send(client, auth, **headers):
    body = {"body": "Hi", "callback_email": "me@example.org"}
    return await client.post(URL, json=body, headers=auth | headers)


async def test_ip_country_and_browser_are_saved(client, db_session):
    auth, _ = await _signed_in(client, "dm-facts@example.com")
    ua = "Mozilla/5.0 (iPhone) Safari"

    r = await _send(client, auth, **{"User-Agent": ua, "CF-IPCountry": "US"})

    assert r.status_code == 201, r.text
    assert set(r.json()) == {"id", "created_at"}  # nothing new goes back to the user
    [row] = await _rows(db_session)
    assert row.sender_ip == "127.0.0.1"  # the test client's address
    assert (row.sender_country, row.sender_browser) == ("US", ua)


@pytest.mark.parametrize("country", [None, "", "USA", "us", "<b", "U S"])
async def test_a_bad_country_is_not_saved(client, db_session, country):
    auth, _ = await _signed_in(client, "dm-country@example.com")
    headers = {} if country is None else {"CF-IPCountry": country}

    r = await _send(client, auth, **headers)

    assert r.status_code == 201, r.text
    [row] = await _rows(db_session)
    assert row.sender_country is None


async def test_a_long_browser_is_cut_to_300(client, db_session):
    auth, _ = await _signed_in(client, "dm-ua@example.com")

    r = await _send(client, auth, **{"User-Agent": "x" * 2000})

    assert r.status_code == 201, r.text
    [row] = await _rows(db_session)
    assert row.sender_browser == "x" * 300


async def test_an_empty_browser_is_not_saved(client, db_session):
    auth, _ = await _signed_in(client, "dm-noua@example.com")

    r = await _send(client, auth, **{"User-Agent": ""})

    assert r.status_code == 201, r.text
    [row] = await _rows(db_session)
    assert row.sender_browser is None
