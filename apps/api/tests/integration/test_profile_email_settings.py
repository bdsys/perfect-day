"""Row 127: the person's time zone and the weekly round-up switch, via PATCH /auth/me."""

from __future__ import annotations

from httpx import AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import NotificationPreferences, User
from tests.integration.photo_helpers import register_and_login

ME = "/v1/auth/me"


async def test_patch_time_zone_saved(client: AsyncClient, db_session: AsyncSession) -> None:
    headers = await register_and_login(client, "tz-saved@example.com")
    assert (await client.get(ME, headers=headers)).json()["time_zone"] is None
    r = await client.patch(ME, json={"time_zone": "America/Los_Angeles"}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["time_zone"] == "America/Los_Angeles"
    assert (await client.get(ME, headers=headers)).json()["time_zone"] == "America/Los_Angeles"
    stored = (
        await db_session.execute(
            select(NotificationPreferences.timezone)
            .join(User, User.id == NotificationPreferences.user_id)
            .where(User.email == "tz-saved@example.com")
        )
    ).scalar_one()
    assert stored == "America/Los_Angeles"


async def test_patch_time_zone_creates_missing_preferences_row(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    headers = await register_and_login(client, "tz-norow@example.com")
    await db_session.execute(delete(NotificationPreferences))
    await db_session.commit()
    r = await client.patch(ME, json={"time_zone": "Europe/Paris"}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["time_zone"] == "Europe/Paris"


async def test_unknown_time_zone_rejected(client: AsyncClient) -> None:
    headers = await register_and_login(client, "tz-bad@example.com")
    for bad in ("Mars/Olympus", "", "../etc/passwd"):
        r = await client.patch(ME, json={"time_zone": bad}, headers=headers)
        assert r.status_code == 422, (bad, r.text)
    assert (await client.get(ME, headers=headers)).json()["time_zone"] is None


async def test_notify_roundup_defaults_on_and_patches_off(client: AsyncClient) -> None:
    headers = await register_and_login(client, "roundup-switch@example.com")
    assert (await client.get(ME, headers=headers)).json()["notify_roundup"] is True
    r = await client.patch(ME, json={"notify_roundup": False}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["notify_roundup"] is False
    assert (await client.get(ME, headers=headers)).json()["notify_roundup"] is False
    r = await client.patch(ME, json={"notify_roundup": None}, headers=headers)
    assert r.status_code == 422
