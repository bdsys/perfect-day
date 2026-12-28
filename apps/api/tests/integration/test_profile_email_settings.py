"""Row 127: the person's time zone and the weekly round-up switch, via PATCH /auth/me."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from httpx import AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin import status_store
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


# R23: the Confirm-your-email reminder shows only when a link was actually sent.


async def _uid(db: AsyncSession, email: str):
    return (await db.execute(select(User.id).where(User.email == email))).scalar_one()


async def test_confirm_pending_after_sign_up(client: AsyncClient) -> None:
    """Sign-up sends the link: a live, unused confirm token."""
    headers = await register_and_login(client, "pending-live@example.com")
    me = (await client.get(ME, headers=headers)).json()
    assert (me["email_verified"], me["confirm_pending"]) == (False, True)


async def test_confirm_pending_false_without_a_token(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """An account from before row 127: unconfirmed, never sent a link."""
    from app.models import EmailToken

    headers = await register_and_login(client, "pending-none@example.com")
    await db_session.execute(delete(EmailToken))
    await db_session.commit()
    me = (await client.get(ME, headers=headers)).json()
    assert (me["email_verified"], me["confirm_pending"]) == (False, False)


async def test_confirm_pending_false_once_used_or_expired(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import update

    from app.models import EmailToken

    headers = await register_and_login(client, "pending-old@example.com")
    uid = await _uid(db_session, "pending-old@example.com")
    now = datetime.now(UTC)
    mine = EmailToken.user_id == uid

    await db_session.execute(
        update(EmailToken).where(mine).values(expires_at=now - timedelta(seconds=1))
    )
    await db_session.commit()
    assert (await client.get(ME, headers=headers)).json()["confirm_pending"] is False

    await db_session.execute(
        update(EmailToken).where(mine).values(expires_at=now + timedelta(days=1), used_at=now)
    )
    await db_session.commit()
    assert (await client.get(ME, headers=headers)).json()["confirm_pending"] is False

    # A reset token is not a confirm link.
    await db_session.execute(update(EmailToken).where(mine).values(used_at=None, purpose="reset"))
    await db_session.commit()
    assert (await client.get(ME, headers=headers)).json()["confirm_pending"] is False


async def test_confirm_pending_false_once_confirmed(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    from datetime import UTC, datetime

    from sqlalchemy import update

    headers = await register_and_login(client, "pending-done@example.com")
    await db_session.execute(
        update(User)
        .where(User.email == "pending-done@example.com")
        .values(email_verified_at=datetime.now(UTC))
    )
    await db_session.commit()
    me = (await client.get(ME, headers=headers)).json()
    assert (me["email_verified"], me["confirm_pending"]) == (True, False)


async def test_restored_from_is_told_for_two_weeks_to_those_who_were_here(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """Row 67: the message after we had to go back to a backup."""
    headers = await register_and_login(client, "was-here@example.com")

    async def told_after(restored_at: datetime) -> str | None:
        value = {"night": "2026-12-22", "at": restored_at.isoformat(), "seq": 1}
        await status_store.set_status_async(
            db_session, status_store.LAST_RESTORE, value, datetime.now(UTC)
        )
        await db_session.commit()
        return (await client.get(ME, headers=headers)).json()["restored_from"]

    now = datetime.now(UTC)
    assert (await client.get(ME, headers=headers)).json()["restored_from"] is None
    assert await told_after(now + timedelta(seconds=5)) == "2026-12-22"
    # They joined after the restore: nothing of theirs is gone.
    assert await told_after(now - timedelta(hours=1)) is None

    user = (
        await db_session.execute(select(User).where(User.email == "was-here@example.com"))
    ).scalar_one()
    user.created_at = now - timedelta(days=60)
    await db_session.commit()
    assert await told_after(now - timedelta(days=13)) == "2026-12-22"
    assert await told_after(now - timedelta(days=15)) is None


async def test_the_sign_in_page_tells_everyone_for_two_weeks_after_a_restore(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """Signed out, so it says nothing about anybody: not the night, not who was here."""
    now = datetime.now(UTC)

    async def answer() -> dict:
        r = await client.get("/v1/auth/sign-in-notice")
        assert r.status_code == 200
        return r.json()

    assert await answer() == {"recently_restored": False}
    for days, told in ((0, True), (13, True), (15, False)):
        value = {"night": "2026-12-22", "at": (now - timedelta(days=days)).isoformat(), "seq": 1}
        await status_store.set_status_async(db_session, status_store.LAST_RESTORE, value, now)
        await db_session.commit()
        assert await answer() == {"recently_restored": told}
