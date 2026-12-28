"""A diary shared with a friend by name, and the bell's two lines about friends (row 147)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.core.security import hash_token
from app.models import DiaryPermission, FriendLink, Invitation
from app.services import friends
from tests.integration.talk_helpers import auth, make_family

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def f(client, db_session):
    """Sam's diary with Mary and Ana in it. Eve is Sam's friend and not in it."""
    family = await make_family(db_session)
    await friends.make_friends(db_session, family.owner.id, family.eve.id)
    await db_session.commit()
    return family


async def add(client, f, who, role: str = "viewer", by=None):
    return await client.post(
        f"/v1/diaries/{f.diary.id}/members",
        json={"user_id": str(who.id), "role": role},
        headers=auth(by or f.owner),
    )


def code(r) -> str:
    """A refusal's code, in either of the shapes the app sends one."""
    body = r.json()
    return body["detail"]["code"] if "detail" in body else body["error"]["message"]


async def bell(client, who) -> list[dict]:
    r = await client.get("/v1/bell", headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()["notices"]


async def new_count(client, who) -> int:
    return (await client.get("/v1/feed/summary", headers=auth(who))).json()["new_notices"]


async def test_a_friend_is_in_at_once_and_the_bell_says_so(client, f):
    assert (await client.get(f"/v1/entries/{f.entry.id}", headers=auth(f.eve))).status_code == 404
    r = await add(client, f, f.eve)
    assert r.status_code == 201, r.text
    assert (r.json()["user_id"], r.json()["role"]) == (str(f.eve.id), "viewer")
    assert (await client.get(f"/v1/entries/{f.entry.id}", headers=auth(f.eve))).status_code == 200
    (line,) = await bell(client, f.eve)
    assert (line["kind"], line["names"], line["diary_name"], line["diary_id"], line["is_new"]) == (
        "diary_shared", ["Sam"], "Nora's Diary", str(f.diary.id), True,
    )  # fmt: skip
    assert await new_count(client, f.eve) == 1
    assert await bell(client, f.mary) == []


async def test_the_line_goes_with_the_diary(client, f):
    await add(client, f, f.eve)
    r = await client.delete(f"/v1/diaries/{f.diary.id}/permissions/{f.eve.id}", headers=auth(f.eve))
    assert r.status_code == 204
    assert (await bell(client, f.eve), await new_count(client, f.eve)) == ([], 0)


async def test_only_friends_and_only_by_the_owner(client, db_session, f):
    from tests.fixtures.factories import make_user

    stranger = await make_user(db_session, display_name="Zed")
    r = await add(client, f, stranger)
    assert (r.status_code, code(r)) == (404, "not_found")
    await friends.make_friends(db_session, f.mary.id, stranger.id)
    await db_session.commit()
    assert (await add(client, f, stranger, by=f.mary)).status_code == 403
    assert (await add(client, f, f.owner)).status_code == 404


async def test_a_friend_being_deleted_cannot_be_added(client, db_session, f):
    f.eve.deleted_at = datetime.now(UTC)
    f.eve.hard_delete_after = datetime.now(UTC) + timedelta(days=7)
    await db_session.commit()
    assert (await add(client, f, f.eve)).status_code == 404


async def test_twice_is_already_member(client, f):
    await add(client, f, f.eve)
    r = await add(client, f, f.eve)
    assert (r.status_code, code(r)) == (409, "already_member")


async def test_the_plan_decides_how_many_and_who_edits(client, db_session, f):
    f.owner.subscription_tier = "free"
    await db_session.commit()
    r = await add(client, f, f.eve, role="editor")
    assert (r.status_code, code(r)) == (403, "tier_limit")
    assert (await add(client, f, f.eve)).status_code == 201  # the third of 3
    from tests.fixtures.factories import make_user

    fourth = await make_user(db_session, display_name="Four")
    await friends.make_friends(db_session, f.owner.id, fourth.id)
    await db_session.commit()
    r = await add(client, f, fourth)
    assert (r.status_code, code(r)) == (403, "tier_limit")


async def test_an_email_invite_still_waiting_makes_way(client, db_session, f):
    f.owner.subscription_tier = "free"
    db_session.add(
        Invitation(
            diary_id=f.diary.id,
            invited_email=f.eve.email,
            role="viewer",
            token=hash_token("t"),
            expires_at=datetime.now(UTC) + timedelta(days=5),
        )  # fmt: skip
    )
    await db_session.commit()  # Mary, Ana and the invite: full
    assert (await add(client, f, f.eve)).status_code == 201
    assert await db_session.scalar(select(func.count()).select_from(Invitation)) == 0
    n = select(func.count()).where(DiaryPermission.diary_id == f.diary.id)
    assert await db_session.scalar(n) == 3


async def test_the_bell_tells_whose_link_it_was(client, db_session, f):
    link = (await client.post("/v1/friend-links", headers=auth(f.owner))).json()
    r = await client.post(
        "/v1/friend-links/accept", json={"token": link["token"]}, headers=auth(f.mary)
    )
    assert r.status_code == 200
    (line,) = await bell(client, f.owner)
    assert (line["kind"], line["names"], line["diary_id"]) == ("friend", ["Mary"], None)
    assert await new_count(client, f.owner) == 1
    assert await bell(client, f.mary) == []
    # No longer friends: nothing to tell.
    body = {"user_id": str(f.mary.id)}
    r = await client.post("/v1/friends/remove", json=body, headers=auth(f.owner))
    assert r.status_code == 204
    assert (await bell(client, f.owner), await new_count(client, f.owner)) == ([], 0)
    assert await db_session.scalar(select(func.count()).select_from(FriendLink)) == 1


async def test_the_owner_never_learns_a_friends_email(client, db_session, f):
    """Only somebody the owner invited by email is shown with one."""
    db_session.add(
        Invitation(
            diary_id=f.diary.id, invited_email=f.mary.email, role="viewer", token=hash_token("m"),
            expires_at=datetime.now(UTC), accepted_at=(at := datetime.now(UTC)),
            accepted_by_user_id=f.mary.id,
        )  # fmt: skip
    )
    await db_session.commit()
    added = await add(client, f, f.eve)
    assert (added.json()["name"], added.json()["email"]) == ("Eve", None)
    changed = await client.patch(
        f"/v1/diaries/{f.diary.id}/permissions/{f.eve.id}",
        json={"role": "editor"},
        headers=auth(f.owner),
    )
    listed = await client.get(f"/v1/diaries/{f.diary.id}/permissions", headers=auth(f.owner))
    for r in (added, changed, listed):
        assert r.status_code in (200, 201) and f.eve.email not in r.text
    emails = {m["user_id"]: m["email"] for m in listed.json()}
    assert (emails[str(f.mary.id)], emails[str(f.eve.id)]) == (f.mary.email, None)
    # The diary changes hands: its new owner didn't type Mary's address.
    f.diary.owned_since = at + timedelta(seconds=1)
    await db_session.commit()
    listed = await client.get(f"/v1/diaries/{f.diary.id}/permissions", headers=auth(f.owner))
    assert [m["email"] for m in listed.json()] == [None, None, None]


async def test_a_friend_without_a_name_cannot_be_picked(client, db_session, f):
    """Two of them would both be "Someone", and a tap lets one in at once."""
    f.eve.display_name = None
    await db_session.commit()
    r = await add(client, f, f.eve)
    assert (r.status_code, code(r)) == (409, "friend_has_no_name")
    assert (await client.get(f"/v1/diaries/{f.diary.id}", headers=auth(f.eve))).status_code == 404
