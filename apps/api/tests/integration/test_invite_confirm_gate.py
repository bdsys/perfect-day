"""An invite opens only for an account whose email is confirmed (rows 98, 127).

Password sign-up never proved the address, so a stranger could register an invitee's
address and accept the invite. The gate sits after the email match, so a wrong-email
visitor learns nothing new from it, and it never shows the diary's name.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from app.models import DiaryPermission, Invitation, User
from tests.integration.sharing_helpers import (
    PASSWORD,
    accept,
    confirm_email,
    invite,
    make_shared_diary,
    register,
    set_name,
)


async def _register_unconfirmed(client, email: str) -> dict[str, str]:
    r = await client.post(
        "/v1/auth/register", json={"ai_agreement": True, "email": email, "password": PASSWORD}
    )
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _secret_name(client, headers, did) -> str:
    secret = f"Secret-{uuid.uuid4().hex[:8]}"
    r = await client.patch(f"/v1/diaries/{did}", json={"name": secret}, headers=headers)
    assert r.status_code == 200, r.text
    return secret


def _assert_unconfirmed(r, owner_name: str | None, secret: str, did: str) -> None:
    assert r.status_code == 403, r.text
    d = r.json()["detail"]
    assert d == {"code": "invite_email_unconfirmed", "details": {"owner_name": owner_name}}
    assert "diary_name" not in r.text
    assert secret not in r.text
    assert did not in r.text


async def test_unconfirmed_account_cannot_preview_or_accept(client, db_session):
    owner, did = await make_shared_diary(client, "gate1@example.com", name="Andrew")
    secret = await _secret_name(client, owner, did)
    created = await invite(client, owner, did, "gate1-mom@example.com")
    mom = await _register_unconfirmed(client, "gate1-mom@example.com")
    for r in (
        await client.get(f"/v1/invitations/{created['token']}", headers=mom),
        await accept(client, mom, created["token"]),
    ):
        _assert_unconfirmed(r, "Andrew", secret, did)
    assert (await db_session.execute(select(DiaryPermission))).scalars().all() == []
    inv = (await db_session.execute(select(Invitation))).scalar_one()
    assert inv.accepted_at is None


async def test_unconfirmed_owner_without_name_is_null(client, db_session):
    owner, did = await make_shared_diary(client, "gate2@example.com")
    secret = await _secret_name(client, owner, did)
    created = await invite(client, owner, did, "gate2-mom@example.com")
    await set_name("gate2@example.com", None)
    mom = await _register_unconfirmed(client, "gate2-mom@example.com")
    r = await client.get(f"/v1/invitations/{created['token']}", headers=mom)
    _assert_unconfirmed(r, None, secret, did)


async def test_unconfirmed_is_checked_before_expiry(client, db_session):
    owner, did = await make_shared_diary(client, "gate3@example.com", name="Andrew")
    secret = await _secret_name(client, owner, did)
    created = await invite(client, owner, did, "gate3-mom@example.com")
    await db_session.execute(
        update(Invitation).values(expires_at=datetime.now(UTC) - timedelta(days=1))
    )
    await db_session.commit()
    mom = await _register_unconfirmed(client, "gate3-mom@example.com")
    r = await accept(client, mom, created["token"])
    _assert_unconfirmed(r, "Andrew", secret, did)


async def test_confirmed_account_accepts(client, db_session):
    owner, did = await make_shared_diary(client, "gate4@example.com", name="Andrew")
    created = await invite(client, owner, did, "gate4-mom@example.com")
    mom = await _register_unconfirmed(client, "gate4-mom@example.com")
    assert (await accept(client, mom, created["token"])).status_code == 403
    await confirm_email("gate4-mom@example.com")
    look = await client.get(f"/v1/invitations/{created['token']}", headers=mom)
    assert look.status_code == 200, look.text
    assert look.json()["diary_name"] == "Shared"
    r = await accept(client, mom, created["token"])
    assert r.status_code == 200, r.text
    assert r.json() == {"diary_id": did}
    mom_id = (
        await db_session.execute(select(User.id).where(User.email == "gate4-mom@example.com"))
    ).scalar_one()
    perm = (await db_session.execute(select(DiaryPermission))).scalar_one()
    assert perm.user_id == mom_id


async def test_wrong_email_still_wins_over_unconfirmed(client, db_session):
    owner, did = await make_shared_diary(client, "gate5@example.com", name="Andrew")
    secret = await _secret_name(client, owner, did)
    created = await invite(client, owner, did, "gate5-mom@example.com")
    other = await _register_unconfirmed(client, "gate5-other@example.com")
    for r in (
        await client.get(f"/v1/invitations/{created['token']}", headers=other),
        await accept(client, other, created["token"]),
    ):
        assert r.status_code == 403, r.text
        assert r.json()["detail"]["code"] == "invite_wrong_email"
        assert secret not in r.text


async def test_confirmed_helper_register_is_confirmed(client, db_session):
    """sharing_helpers.register gives a confirmed account, so older sharing tests hold."""
    headers = await register(client, "gate6@example.com")
    me = (await client.get("/v1/auth/me", headers=headers)).json()
    assert me["email_verified"] is True
