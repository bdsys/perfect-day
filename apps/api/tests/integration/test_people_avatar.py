"""Row 121: a diary's members can load its owner's picture, and nobody else's."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, select

from app.core.security import create_access_token
from app.models import Diary, DiaryPermission, EntryComment, EntryReaction, User, UserAvatar
from tests.fixtures.factories import make_diary, make_entry, make_user
from tests.integration.photo_helpers import jpeg_with_exif, register_and_login

ME = "/v1/auth/me/avatar"


def _auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id)}"}


async def _with_picture(client, db_session, email: str) -> tuple[User, dict[str, str]]:
    auth = await register_and_login(client, email)
    r = await client.put(
        ME, content=jpeg_with_exif(), headers={**auth, "Content-Type": "image/jpeg"}
    )
    assert r.status_code == 200
    user = (await db_session.execute(select(User).where(User.email == email))).scalar_one()
    return user, auth


@pytest.fixture
async def family(client, db_session):
    owner, owner_auth = await _with_picture(client, db_session, "face@example.com")
    member = await make_user(db_session)
    diary = await make_diary(db_session, owner)
    db_session.add(DiaryPermission(diary_id=diary.id, user_id=member.id, role="viewer"))
    await db_session.commit()
    return owner, owner_auth, member, diary


async def _get(client, who: User, target: User):
    return await client.get(f"/v1/people/{target.id}/avatar", headers=_auth(who))


async def test_member_and_owner_get_the_owners_picture(client, family):
    owner, owner_auth, member, _ = family
    r = await _get(client, member, owner)
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    assert r.headers["cache-control"] == "private, no-store"
    assert r.content == (await client.get(ME, headers=owner_auth)).content
    assert (await _get(client, owner, owner)).status_code == 200


async def test_nobody_else_gets_it(client, db_session, family):
    owner, _, member, diary = family
    stranger = await make_user(db_session)
    assert (await _get(client, stranger, owner)).status_code == 404
    assert (await client.get(f"/v1/people/{owner.id}/avatar")).status_code == 401

    # A fellow member isn't the owner: their picture stays their own.
    cousin, _ = await _with_picture(client, db_session, "cousin@example.com")
    db_session.add(DiaryPermission(diary_id=diary.id, user_id=cousin.id, role="viewer"))
    await db_session.commit()
    assert (await _get(client, member, cousin)).status_code == 404
    assert (await _get(client, owner, cousin)).status_code == 404


async def test_removed_member_loses_it(client, db_session, family):
    owner, _, member, _ = family
    await db_session.execute(delete(DiaryPermission).where(DiaryPermission.user_id == member.id))
    await db_session.commit()
    assert (await _get(client, member, owner)).status_code == 404


async def test_deleted_diary_does_not_count(client, db_session, family):
    owner, _, member, diary = family
    (await db_session.get(Diary, diary.id)).deleted_at = datetime.now(UTC)
    await db_session.commit()
    assert (await _get(client, member, owner)).status_code == 404


async def test_icon_instead_of_a_picture_is_404(client, db_session, family):
    owner, owner_auth, member, _ = family
    r = await client.patch("/v1/auth/me", json={"avatar_icon": "cat"}, headers=owner_auth)
    assert r.status_code == 200, r.text
    assert (await _get(client, member, owner)).status_code == 404


async def test_a_missing_file_is_404_and_changes_nothing(
    client, db_session, family, s3_client, photos_bucket
):
    owner, _, member, _ = family
    key = owner.avatar_s3_key
    s3_client.delete_object(Bucket=photos_bucket, Key=key)
    assert (await _get(client, member, owner)).status_code == 404
    await db_session.refresh(owner)
    assert owner.avatar_s3_key == key
    kept = (
        await db_session.execute(select(UserAvatar).where(UserAvatar.user_id == owner.id))
    ).scalar_one()
    assert kept.missing_since is None


async def test_a_commenters_picture_is_for_people_in_that_diary(client, db_session, family):
    """Row 122: everyone in the diary, only while the comment can be read there and the
    writer is still in the diary."""
    owner, _, member, diary = family
    cousin, _ = await _with_picture(client, db_session, "cousin@example.com")
    membership = DiaryPermission(diary_id=diary.id, user_id=cousin.id, role="viewer")
    db_session.add(membership)
    entry = await make_entry(db_session, diary, status="published")
    stranger = await make_user(db_session)

    async def seen_by() -> list[int]:
        return [(await _get(client, who, cousin)).status_code for who in (owner, member, stranger)]

    db_session.add(EntryReaction(entry_id=entry.id, user_id=cousin.id, kind="love"))
    await db_session.commit()
    assert await seen_by() == [404, 404, 404]  # a reaction shows a name only

    db_session.add(EntryComment(entry_id=entry.id, user_id=cousin.id, body="Hi"))
    await db_session.commit()
    assert await seen_by() == [200, 200, 404]

    entry.status = "draft"
    await db_session.commit()
    assert await seen_by() == [404, 404, 404]
    entry.status = "published"
    await db_session.commit()
    assert await seen_by() == [200, 200, 404]

    await db_session.delete(membership)
    await db_session.commit()
    assert await seen_by() == [404, 404, 404]


async def test_a_picture_never_crosses_diaries(client, db_session, family):
    """A picture is never shown through a diary only one of the two is in."""
    owner, _, member, _ = family
    cousin, _ = await _with_picture(client, db_session, "cousin@example.com")
    cousins_diary = await make_diary(db_session, cousin, name="Cousins")
    db_session.add(DiaryPermission(diary_id=cousins_diary.id, user_id=owner.id, role="viewer"))
    entry = await make_entry(db_session, cousins_diary, status="published")
    db_session.add(EntryComment(entry_id=entry.id, user_id=cousin.id, body="Hi"))
    await db_session.commit()
    assert (await _get(client, owner, cousin)).status_code == 200
    assert (await _get(client, member, cousin)).status_code == 404
