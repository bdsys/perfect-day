"""A refresh whose answer never reached the browser must not sign the person out.

Refresh tokens rotate: each refresh hands out a new one and revokes the one it was given. A
phone that loses its connection at that moment keeps the old token, and its next refresh,
about 15 minutes later, used to look like theft. The old token is taken again as long as the
one that replaced it was never used; once that one has been used, it is reuse, as before.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

from httpx import AsyncClient, Response
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_token
from app.models import RefreshToken
from tests.integration.sharing_helpers import PASSWORD


async def _signed_in(client: AsyncClient, email: str) -> str:
    """A new account; returns its first refresh token."""
    r = await client.post(
        "/v1/auth/register", json={"ai_agreement": True, "email": email, "password": PASSWORD}
    )
    assert r.status_code == 201, r.text
    client.cookies.clear()
    return r.cookies["refresh_token"]


async def _send(client: AsyncClient, path: str, token: str) -> Response:
    # The cookie is Secure, so the http:// client never sends it itself.
    r = await client.post(f"/v1/auth/{path}", headers={"Cookie": f"refresh_token={token}"})
    client.cookies.clear()
    return r


async def _refresh(client: AsyncClient, token: str) -> Response:
    return await _send(client, "refresh", token)


async def _refreshed(client: AsyncClient, token: str) -> str:
    """Refreshes, and returns the new refresh token."""
    r = await _refresh(client, token)
    assert r.status_code == 200, r.text
    return r.cookies["refresh_token"]


async def _later(db: AsyncSession) -> None:
    """A quarter of an hour goes by: the access token has run out."""
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.revoked_at.is_not(None))
        .values(revoked_at=RefreshToken.revoked_at - timedelta(minutes=15))
    )
    await db.commit()


async def _live(db: AsyncSession, token: str) -> int:
    family = select(RefreshToken.family_id).where(RefreshToken.token_hash == hash_token(token))
    count = await db.scalar(
        select(func.count())
        .select_from(RefreshToken)
        .where(
            RefreshToken.family_id == family.scalar_subquery(), RefreshToken.revoked_at.is_(None)
        )
    )
    await db.commit()
    return count or 0


def _assert_reuse(r: Response) -> None:
    assert r.status_code == 401, r.text
    assert r.json()["error"]["message"] == "token_reuse_detected"


async def test_a_lost_answer_does_not_sign_out(client: AsyncClient, db_session: AsyncSession):
    kept = await _signed_in(client, "lost@example.com")
    lost = await _refreshed(client, kept)  # the browser never sees this one
    await _later(db_session)

    new = await _refreshed(client, kept)

    assert new not in (kept, lost)
    assert await _live(db_session, kept) == 1
    await _later(db_session)
    assert await _refreshed(client, new)


async def test_a_retry_inside_the_grace_window_does_not_sign_out_later(
    client: AsyncClient, db_session: AsyncSession
):
    """The retry gets an access token but no new cookie, so the old token comes back."""
    kept = await _signed_in(client, "lost-retry@example.com")
    await _refreshed(client, kept)
    retry = await _refresh(client, kept)
    assert retry.status_code == 200, retry.text
    assert "refresh_token" not in retry.cookies
    await _later(db_session)

    assert await _refreshed(client, kept)


async def test_answers_lost_twice_in_a_row_do_not_sign_out(
    client: AsyncClient, db_session: AsyncSession
):
    kept = await _signed_in(client, "lost-twice@example.com")
    for _ in range(3):
        await _refreshed(client, kept)
        await _later(db_session)

    assert await _refreshed(client, kept)
    assert await _live(db_session, kept) == 1


async def test_two_tabs_after_a_lost_answer_leave_one_live_token(
    client: AsyncClient, db_session: AsyncSession
):
    kept = await _signed_in(client, "lost-tabs@example.com")
    await _refreshed(client, kept)
    await _later(db_session)

    both = await asyncio.gather(_refresh(client, kept), _refresh(client, kept))

    assert [r.status_code for r in both] == [200, 200]
    new = [r.cookies["refresh_token"] for r in both if "refresh_token" in r.cookies]
    assert len(new) == 1  # one tab replaces the cookie; the other must not overwrite it
    assert await _live(db_session, kept) == 1
    await _later(db_session)
    assert await _refreshed(client, new[0])


async def test_an_old_token_whose_successor_was_used_is_theft(
    client: AsyncClient, db_session: AsyncSession
):
    stolen = await _signed_in(client, "lost-theft@example.com")
    second = await _refreshed(client, stolen)
    await _later(db_session)
    third = await _refreshed(client, second)
    await _later(db_session)

    _assert_reuse(await _refresh(client, stolen))
    _assert_reuse(await _refresh(client, third))


async def test_a_thief_with_the_old_token_is_out_when_the_owner_returns(
    client: AsyncClient, db_session: AsyncSession
):
    """The answer was not lost: the owner holds the successor, not used yet, when someone
    else presents the old token. The owner's next refresh ends the whole family."""
    stolen = await _signed_in(client, "lost-thief@example.com")
    owners = await _refreshed(client, stolen)
    await _later(db_session)
    thiefs = await _refreshed(client, stolen)
    await _later(db_session)

    _assert_reuse(await _refresh(client, owners))
    _assert_reuse(await _refresh(client, thiefs))
    _assert_reuse(await _refresh(client, stolen))


async def test_signing_out_with_the_old_token_ends_the_session(
    client: AsyncClient, db_session: AsyncSession
):
    """After a lost answer the browser signs out with the old token, the only one it has."""
    kept = await _signed_in(client, "lost-logout@example.com")
    await _refreshed(client, kept)
    assert (await _send(client, "logout", kept)).status_code == 204

    assert await _live(db_session, kept) == 0
    _assert_reuse(await _refresh(client, kept))


async def test_signing_out_everywhere_ends_a_session_whose_answer_was_lost(
    client: AsyncClient, db_session: AsyncSession
):
    """A password reset revokes the same way (`claim_account`)."""
    kept = await _signed_in(client, "lost-everywhere@example.com")
    access = (await _refresh(client, kept)).json()["access_token"]
    r = await client.post("/v1/auth/logout-all", headers={"Authorization": f"Bearer {access}"})
    assert r.status_code == 204, r.text
    await _later(db_session)

    _assert_reuse(await _refresh(client, kept))
