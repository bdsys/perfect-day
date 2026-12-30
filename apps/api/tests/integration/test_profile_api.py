"""Profile API: /me carries the unit and avatar; PATCH /auth/me saves the unit and icon."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from tests.integration.photo_helpers import register_and_login

ME = "/v1/auth/me"


async def test_me_defaults(client: AsyncClient) -> None:
    headers = await register_and_login(client, "profile-defaults@example.com")
    body = (await client.get(ME, headers=headers)).json()
    assert body["temperature_unit"] == "F"
    assert body["theme"] == "system"
    assert body["avatar"] == {"kind": "initial"}
    assert body["deletion_scheduled_for"] is None


async def test_patch_unit(client: AsyncClient) -> None:
    headers = await register_and_login(client, "profile-unit@example.com")
    r = await client.patch(ME, json={"temperature_unit": "C"}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["temperature_unit"] == "C"
    assert (await client.get(ME, headers=headers)).json()["temperature_unit"] == "C"


@pytest.mark.parametrize("theme", ["system", "light", "dark"])
async def test_patch_theme(client: AsyncClient, theme: str) -> None:
    headers = await register_and_login(client, f"profile-theme-{theme}@example.com")
    if theme == "system":
        await client.patch(ME, json={"theme": "dark"}, headers=headers)
    before = (await client.get(ME, headers=headers)).json()
    r = await client.patch(ME, json={"theme": theme}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json() == {**before, "theme": theme}
    assert (await client.get(ME, headers=headers)).json() == {**before, "theme": theme}


@pytest.mark.parametrize("theme", [None, "", "blue", "Dark", 1])
async def test_patch_theme_rejects(client: AsyncClient, theme: object) -> None:
    headers = await register_and_login(client, "profile-theme-bad@example.com")
    r = await client.patch(ME, json={"theme": theme}, headers=headers)
    assert r.status_code == 422, r.text
    assert (await client.get(ME, headers=headers)).json()["theme"] == "system"


async def test_patch_unit_keeps_theme(client: AsyncClient) -> None:
    headers = await register_and_login(client, "profile-theme-kept@example.com")
    await client.patch(ME, json={"theme": "dark"}, headers=headers)
    r = await client.patch(ME, json={"temperature_unit": "C"}, headers=headers)
    assert r.json()["theme"] == "dark"


async def test_patch_display_name(client: AsyncClient) -> None:
    headers = await register_and_login(client, "profile-name@example.com")
    r = await client.patch(ME, json={"display_name": "  Andrew L  "}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["display_name"] == "Andrew L"
    assert (await client.get(ME, headers=headers)).json()["display_name"] == "Andrew L"


@pytest.mark.parametrize("name", [None, "", "   ", "x" * 101])
async def test_patch_display_name_rejects(client: AsyncClient, name: object) -> None:
    headers = await register_and_login(client, "profile-name-bad@example.com")
    r = await client.patch(ME, json={"display_name": name}, headers=headers)
    assert r.status_code == 422, r.text


async def test_patch_icon_then_initial(client: AsyncClient) -> None:
    headers = await register_and_login(client, "profile-icon@example.com")
    r = await client.patch(ME, json={"avatar_icon": "panda"}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["avatar"] == {"kind": "icon", "name": "panda"}
    assert (await client.get(ME, headers=headers)).json()["avatar"] == {
        "kind": "icon",
        "name": "panda",
    }
    r = await client.patch(ME, json={"avatar_icon": None}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["avatar"] == {"kind": "initial"}


async def test_patch_absent_key_changes_nothing(client: AsyncClient) -> None:
    headers = await register_and_login(client, "profile-absent@example.com")
    await client.patch(ME, json={"avatar_icon": "cat"}, headers=headers)
    r = await client.patch(ME, json={"temperature_unit": "C"}, headers=headers)
    assert r.json()["avatar"] == {"kind": "icon", "name": "cat"}


async def test_choosing_icon_clears_photo(client: AsyncClient, db_session: AsyncSession) -> None:
    headers = await register_and_login(client, "profile-photo@example.com")
    await db_session.execute(
        update(User)
        .where(User.email == "profile-photo@example.com")
        .values(avatar_s3_key="u/avatar/x.jpg", avatar_dek_ciphertext=b"dek")
    )
    await db_session.commit()
    assert (await client.get(ME, headers=headers)).json()["avatar"] == {"kind": "photo"}
    r = await client.patch(ME, json={"avatar_icon": "dog"}, headers=headers)
    assert r.json()["avatar"] == {"kind": "icon", "name": "dog"}
    await db_session.rollback()
    row = (
        await db_session.execute(
            User.__table__.select().where(User.email == "profile-photo@example.com")
        )
    ).one()
    assert row.avatar_s3_key is None
    assert row.avatar_dek_ciphertext is None


@pytest.mark.parametrize(
    "body",
    [
        {"temperature_unit": "K"},
        {"temperature_unit": None},
        {"avatar_icon": "unicorn"},
        {"email": "x@y.z"},
    ],
)
async def test_patch_rejects(client: AsyncClient, body: dict[str, object]) -> None:
    headers = await register_and_login(client, "profile-rejects@example.com")
    r = await client.patch(ME, json=body, headers=headers)
    assert r.status_code == 422, r.text


async def test_patch_needs_active_account(client: AsyncClient, db_session: AsyncSession) -> None:
    headers = await register_and_login(client, "profile-pending@example.com")
    now = datetime.now(tz=UTC)
    await db_session.execute(
        update(User)
        .where(User.email == "profile-pending@example.com")
        .values(deleted_at=now, hard_delete_after=now + timedelta(days=7))
    )
    await db_session.commit()
    r = await client.patch(ME, json={"temperature_unit": "C"}, headers=headers)
    assert r.status_code == 403
    assert r.json()["error"]["message"] == "account_pending_deletion"
    me = await client.get(ME, headers=headers)
    assert me.json()["deletion_scheduled_for"] is not None


async def test_notice_settings_are_on_and_change_separately(client: AsyncClient) -> None:
    headers = await register_and_login(client, "profile-notices@example.com")
    before = (await client.get(ME, headers=headers)).json()
    assert (before["notify_comments"], before["notify_reactions"]) == (True, True)
    assert before["notify_diary"] is True

    r = await client.patch(ME, json={"notify_reactions": False}, headers=headers)
    assert r.status_code == 200
    assert r.json() == {**before, "notify_reactions": False}
    r = await client.patch(
        ME, json={"notify_comments": False, "notify_reactions": True}, headers=headers
    )
    assert r.json() == {**before, "notify_comments": False}
    assert (await client.get(ME, headers=headers)).json() == {**before, "notify_comments": False}
    r = await client.patch(
        ME, json={"notify_comments": True, "notify_diary": False}, headers=headers
    )
    assert r.json() == {**before, "notify_diary": False}
    assert (await client.get(ME, headers=headers)).json() == {**before, "notify_diary": False}


async def test_gifs_show_by_themselves_until_turned_off(client: AsyncClient) -> None:
    headers = await register_and_login(client, "profile-gifs@example.com")
    before = (await client.get(ME, headers=headers)).json()
    assert before["show_gifs"] is True
    r = await client.patch(ME, json={"show_gifs": False}, headers=headers)
    assert r.json() == {**before, "show_gifs": False}
    r = await client.patch(ME, json={"notify_diary": False}, headers=headers)
    assert r.json() == {**before, "show_gifs": False, "notify_diary": False}
    r = await client.patch(ME, json={"show_gifs": True}, headers=headers)
    assert r.json() == {**before, "notify_diary": False}


@pytest.mark.parametrize(
    "field", ["notify_comments", "notify_reactions", "notify_diary", "show_gifs"]
)
async def test_notice_settings_refuse_null(client: AsyncClient, field: str) -> None:
    headers = await register_and_login(client, "profile-notices-null@example.com")
    assert (await client.patch(ME, json={field: None}, headers=headers)).status_code == 422
