"""Friends (row 147): the link, the list, the automatic ones, and what being friends opens."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, update

from app.core.security import hash_token
from app.models import (
    DeletionRecord,
    DiaryPermission,
    FriendLink,
    Friendship,
    Invitation,
    User,
)
from app.services import friends
from tests.fixtures.factories import make_diary, make_entry, make_user
from tests.integration.sharing_helpers import accept, invite, make_shared_diary, register
from tests.integration.talk_helpers import auth, make_family

pytestmark = pytest.mark.asyncio

LINKS = "/v1/friend-links"


@pytest.fixture
async def people(client, db_session):
    """Sam, Kate and Eve: three accounts that have nothing to do with each other."""
    return [await make_user(db_session, display_name=n) for n in ("Sam", "Kate", "Eve")]


async def new_link(client, who: User) -> dict:
    r = await client.post(LINKS, headers=auth(who))
    assert r.status_code == 201, r.text
    return r.json()


async def look(client, who: User, token: str):
    return await client.post(f"{LINKS}/look", json={"token": token}, headers=auth(who))


async def accept_link(client, who: User, token: str):
    return await client.post(f"{LINKS}/accept", json={"token": token}, headers=auth(who))


async def listed(client, who: User) -> dict:
    r = await client.get("/v1/friends", headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()


async def names(client, who: User) -> list[str]:
    return [f["name"] for f in (await listed(client, who))["friends"]]


async def rows(db) -> int:
    return await db.scalar(select(func.count()).select_from(Friendship))


async def remove(client, who: User, friend: User):
    body = {"user_id": str(friend.id)}
    return await client.post("/v1/friends/remove", json=body, headers=auth(who))


def inactive(r) -> bool:
    return r.status_code == 404 and code(r) == "link_inactive"


def code(r) -> str:
    """A refusal's code, in either of the shapes the app sends one."""
    body = r.json()
    return body["detail"]["code"] if "detail" in body else body["error"]["message"]


# --- the link -----------------------------------------------------------------------------


async def test_a_link_makes_two_people_friends_and_then_stops(client, people):
    sam, kate, eve = people
    link = await new_link(client, sam)
    seen = await look(client, kate, link["token"])
    assert seen.status_code == 200
    assert (seen.json()["state"], seen.json()["person"]["name"]) == ("open", "Sam")
    assert sam.email not in seen.text
    assert await names(client, kate) == []  # looking is not accepting

    r = await accept_link(client, kate, link["token"])
    assert r.status_code == 200 and r.json()["person"]["name"] == "Sam"
    assert (await names(client, sam), await names(client, kate)) == (["Kate"], ["Sam"])
    assert (await listed(client, sam))["links"] == []
    assert inactive(await look(client, eve, link["token"]))
    assert inactive(await accept_link(client, eve, link["token"]))
    assert await names(client, eve) == []


async def test_every_dead_link_gives_the_same_answer(client, db_session, people):
    sam, kate, eve = people
    used, off, old = [await new_link(client, sam) for _ in range(3)]
    await accept_link(client, eve, used["token"])
    r = await client.delete(f"{LINKS}/{off['id']}", headers=auth(sam))
    assert r.status_code == 204
    await db_session.execute(
        update(FriendLink)
        .where(FriendLink.id == old["id"])
        .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
    )
    await db_session.commit()
    answers = [
        r.text
        for token in ("made-up", used["token"], off["token"], old["token"])
        for r in (await look(client, kate, token), await accept_link(client, kate, token))
        if inactive(r)
    ]
    assert len(answers) == 8
    assert {a.split('"request_id"')[0] for a in answers} == {answers[0].split('"request_id"')[0]}


async def test_a_link_works_for_a_week_and_can_be_copied_again(client, people):
    link = await new_link(client, people[0])
    days = datetime.fromisoformat(link["expires_at"]) - datetime.now(UTC)
    assert timedelta(days=6, hours=23) < days <= timedelta(days=7)
    assert (await listed(client, people[0]))["links"] == [link]


async def test_your_own_link_says_so_and_stays_open(client, people):
    sam, kate, _ = people
    link = await new_link(client, sam)
    assert (await look(client, sam, link["token"])).json()["state"] == "own"
    r = await accept_link(client, sam, link["token"])
    assert (r.status_code, code(r)) == (409, "own_link")
    assert (await accept_link(client, kate, link["token"])).status_code == 200


async def test_already_friends_is_no_error_and_keeps_the_link_for_someone_else(
    client, db_session, people
):
    sam, kate, eve = people
    await friends.make_friends(db_session, sam.id, kate.id)
    await db_session.commit()
    link = await new_link(client, sam)
    assert (await look(client, kate, link["token"])).json()["state"] == "friends"
    assert (await accept_link(client, kate, link["token"])).status_code == 200
    assert await rows(db_session) == 1
    assert (await accept_link(client, eve, link["token"])).status_code == 200


async def test_two_people_with_one_link_at_the_same_moment(client, db_session, people):
    sam, kate, eve = people
    token = (await new_link(client, sam))["token"]
    both = await asyncio.gather(accept_link(client, kate, token), accept_link(client, eve, token))
    assert sorted(r.status_code for r in both) == [200, 404]
    assert await rows(db_session) == 1


async def test_both_need_a_name(client, db_session, people):
    sam, *_ = people
    nameless = await make_user(db_session)
    r = await client.post(LINKS, headers=auth(nameless))
    assert (r.status_code, code(r)) == (409, "display_name_required")
    token = (await new_link(client, sam))["token"]
    r = await accept_link(client, nameless, token)
    assert (r.status_code, code(r)) == (409, "display_name_required")
    await db_session.execute(update(User).where(User.id == nameless.id).values(display_name="Nan"))
    await db_session.commit()
    assert (await accept_link(client, nameless, token)).status_code == 200


async def test_nobody_turns_off_someone_elses_link(client, people):
    sam, kate, _ = people
    link = await new_link(client, sam)
    r = await client.delete(f"{LINKS}/{link['id']}", headers=auth(kate))
    assert r.status_code == 404
    assert (await look(client, kate, link["token"])).status_code == 200


async def test_the_link_of_someone_being_deleted_is_dead(client, db_session, people):
    sam, kate, _ = people
    token = (await new_link(client, sam))["token"]
    sam.deleted_at = datetime.now(UTC)
    sam.hard_delete_after = datetime.now(UTC) + timedelta(days=7)
    await db_session.commit()
    assert inactive(await look(client, kate, token))
    assert inactive(await accept_link(client, kate, token))


# --- limits -------------------------------------------------------------------------------


async def test_at_most_20_open_links(client, people):
    sam, *_ = people
    made = [await new_link(client, sam) for _ in range(friends.MAX_LINKS)]
    r = await client.post(LINKS, headers=auth(sam))
    assert (r.status_code, code(r)) == (409, "too_many_friend_links")
    await client.delete(f"{LINKS}/{made[0]['id']}", headers=auth(sam))
    await new_link(client, sam)


async def test_at_most_200_friends_but_a_diary_invite_always_works(client, db_session, monkeypatch):
    monkeypatch.setattr(friends, "MAX_FRIENDS", 1)
    owner, diary_id = await make_shared_diary(client, "full@example.com", tier="family")
    for who in ("one@example.com", "two@example.com"):
        theirs = await register(client, who)
        token = (await invite(client, owner, diary_id, who))["token"]
        assert (await accept(client, theirs, token)).status_code == 200
    assert await rows(db_session) == 2
    r = await client.post(LINKS, headers=owner)
    assert (r.status_code, code(r)) == (409, "too_many_friends")


async def test_accepting_is_refused_when_either_is_full(client, db_session, people, monkeypatch):
    sam, kate, eve = people
    token = (await new_link(client, sam))["token"]
    await friends.make_friends(db_session, kate.id, eve.id)
    await db_session.commit()
    monkeypatch.setattr(friends, "MAX_FRIENDS", 1)
    r = await accept_link(client, kate, token)
    assert (r.status_code, code(r)) == (409, "too_many_friends")


# --- the list -----------------------------------------------------------------------------


async def test_the_list_says_which_diaries_you_share(client, db_session):
    f = await make_family(db_session)
    await friends.make_friends(db_session, f.owner.id, f.mary.id)
    await friends.make_friends(db_session, f.owner.id, f.eve.id)
    await db_session.commit()
    mine = {p["name"]: p["diaries"] for p in (await listed(client, f.owner))["friends"]}
    assert mine == {
        "Eve": [],
        "Mary": [{"id": str(f.diary.id), "name": "Nora's Diary", "yours": True}],
    }
    (sam,) = (await listed(client, f.mary))["friends"]
    assert sam["diaries"] == [{"id": str(f.diary.id), "name": "Nora's Diary", "yours": False}]


async def test_someone_being_deleted_is_away_and_comes_back(client, db_session, people):
    sam, kate, _ = people
    await friends.make_friends(db_session, sam.id, kate.id)
    kate.deleted_at = datetime.now(UTC)
    kate.hard_delete_after = datetime.now(UTC) + timedelta(days=7)
    await db_session.commit()
    assert await names(client, sam) == []
    assert not await friends.are_friends(db_session, sam.id, kate.id)
    kate.deleted_at = kate.hard_delete_after = None
    await db_session.commit()
    assert await names(client, sam) == ["Kate"]


async def opens(client, who: User, diary) -> bool:
    r = await client.get(f"/v1/diaries/{diary.id}", headers=auth(who))
    assert r.status_code in (200, 404), r.text
    return r.status_code == 200


async def test_removing_a_friend_ends_what_you_shared_with_them(client, db_session):
    f = await make_family(db_session)
    trashed = await make_diary(db_session, f.owner, name="In the trash")
    trashed.deleted_at = datetime.now(UTC)
    db_session.add(DiaryPermission(diary_id=trashed.id, user_id=f.mary.id, role="viewer"))
    f.diary.handover_to_user_id = f.mary.id
    for who in (f.mary, f.ana):
        await friends.make_friends(db_session, f.owner.id, who.id)
    waiting = {"role": "viewer", "expires_at": datetime.now(UTC) + timedelta(days=5)}
    for email in (f.mary.email, "gran@example.com"):
        db_session.add(
            Invitation(diary_id=f.diary.id, invited_email=email, token=hash_token(email), **waiting)
        )
    await db_session.commit()
    r = await remove(client, f.owner, f.mary)
    assert r.status_code == 204
    assert await names(client, f.owner) == ["Ana"]
    assert not await opens(client, f.mary, f.diary)
    assert await opens(client, f.ana, f.diary)
    # Taken out of the trash, the other diary is not theirs to read again either.
    left = select(DiaryPermission.diary_id).where(DiaryPermission.user_id == f.mary.id)
    assert (await db_session.scalars(left)).all() == []
    assert (await db_session.scalars(select(Invitation.invited_email))).all() == [
        "gran@example.com"
    ]
    await db_session.refresh(f.diary)
    assert f.diary.handover_to_user_id is None
    # A restored backup ends the same again: two diaries and one invite.
    kinds = await db_session.scalars(
        select(DeletionRecord.subject).where(DeletionRecord.subject.in_(("member", "invitation")))
    )
    assert sorted(kinds) == ["invitation", "member", "member"]


async def test_removing_a_friend_can_leave_the_diaries_shared(client, db_session):
    f = await make_family(db_session)
    await friends.make_friends(db_session, f.owner.id, f.mary.id)
    await db_session.commit()
    body = {"user_id": str(f.mary.id), "keep_access": True}
    r = await client.post("/v1/friends/remove", json=body, headers=auth(f.owner))
    assert r.status_code == 204
    assert await names(client, f.owner) == []
    assert await opens(client, f.mary, f.diary)


async def test_removing_the_owner_of_a_diary_you_are_in_leaves_you_in_it(client, db_session):
    f = await make_family(db_session)
    await friends.make_friends(db_session, f.owner.id, f.mary.id)
    await db_session.commit()
    assert (await remove(client, f.mary, f.owner)).status_code == 204
    assert (await names(client, f.owner), await names(client, f.mary)) == ([], [])
    assert await opens(client, f.mary, f.diary)
    assert (await remove(client, f.mary, f.owner)).status_code == 404


async def test_a_friend_who_removed_you_first_still_loses_your_diary(client, db_session):
    """Your page still had them on it and said what Remove would do."""
    f = await make_family(db_session)
    await friends.make_friends(db_session, f.owner.id, f.mary.id)
    await db_session.commit()
    assert (await remove(client, f.mary, f.owner)).status_code == 204
    assert (await remove(client, f.owner, f.mary)).status_code == 204
    assert not await opens(client, f.mary, f.diary)


async def test_removing_nobody_is_a_404(client, people):
    sam, kate, _ = people
    assert (await remove(client, sam, kate)).status_code == 404
    nobody = {"user_id": str(uuid.uuid4())}
    r = await client.post("/v1/friends/remove", json=nobody, headers=auth(sam))
    assert r.status_code == 404


# --- what it opens ------------------------------------------------------------------------


async def test_a_friend_can_open_nothing_that_was_not_shared(client, db_session, people):
    sam, kate, _ = people
    diary = await make_diary(db_session, sam)
    entry = await make_entry(db_session, diary, status="published")
    await friends.make_friends(db_session, sam.id, kate.id)
    await db_session.commit()
    for path in (
        f"/v1/diaries/{diary.id}",
        f"/v1/diaries/{diary.id}/entries",
        f"/v1/diaries/{diary.id}/permissions",
        f"/v1/entries/{entry.id}",
        f"/v1/entries/{entry.id}/talk",
    ):
        assert (await client.get(path, headers=auth(kate))).status_code == 404, path
    assert (await client.get("/v1/diaries", headers=auth(kate))).json() == []
    assert (await client.get("/v1/feed", headers=auth(kate))).json()["entries"] == []


async def test_the_picture_rule(db_session, people):
    from app.routers.v1.people import may_see_picture

    sam, kate, eve = people

    async def sees(who: User) -> bool:
        found = select(User.id).where(User.id == sam.id, may_see_picture(who.id))
        return await db_session.scalar(found) is not None

    await friends.make_friends(db_session, sam.id, kate.id)
    await db_session.commit()
    assert (await sees(kate), await sees(eve), await sees(sam)) == (True, False, True)


# --- made by themselves -------------------------------------------------------------------


async def test_accepting_a_diary_invite_makes_the_owner_a_friend_and_nobody_else(
    client, db_session
):
    owner, diary_id = await make_shared_diary(client, "sam@example.com", tier="family")
    for who in ("mom@example.com", "wife@example.com"):
        theirs = await register(client, who)
        token = (await invite(client, owner, diary_id, who))["token"]
        assert (await accept(client, theirs, token)).status_code == 200
        r = await client.get("/v1/friends", headers=theirs)
        assert [p["name"] for p in r.json()["friends"]] == ["Sam"]
    assert await rows(db_session) == 2


async def test_leaving_a_diary_keeps_the_friend(client, db_session):
    owner, diary_id = await make_shared_diary(client, "sam@example.com")
    theirs = await register(client, "mom@example.com")
    token = (await invite(client, owner, diary_id, "mom@example.com"))["token"]
    await accept(client, theirs, token)
    mom = await db_session.scalar(select(User.id).where(User.email == "mom@example.com"))
    r = await client.delete(f"/v1/diaries/{diary_id}/permissions/{mom}", headers=owner)
    assert r.status_code == 204
    assert await rows(db_session) == 1


async def test_a_diary_that_changes_hands_makes_its_people_the_new_owners_friends(db_session):
    from app.workers.handover import give_diary

    f = await make_family(db_session)
    await give_diary(db_session, f.diary, f.mary.id)
    await db_session.commit()
    assert {u.id for u in await friends.friends_of(db_session, f.mary.id)} == {f.ana.id}


async def test_a_removed_friend_comes_back_by_an_invite_never_by_itself(client, db_session):
    from app.workers.handover import give_diary

    f = await make_family(db_session)
    await friends.make_friends(db_session, f.mary.id, f.ana.id)
    await db_session.commit()
    assert (await remove(client, f.ana, f.mary)).status_code == 204
    await give_diary(db_session, f.diary, f.mary.id)
    await db_session.commit()
    assert await friends.friends_of(db_session, f.mary.id) == []
    token = (await new_link(client, f.ana))["token"]
    assert (await accept_link(client, f.mary, token)).status_code == 200
    assert await names(client, f.mary) == ["Ana"]


async def test_the_list_says_who_has_no_name_yet(client, db_session, people):
    sam, kate, _ = people
    kate.display_name = None
    await friends.make_friends(db_session, sam.id, kate.id)
    await db_session.commit()
    (friend,) = (await listed(client, sam))["friends"]
    assert (friend["name"], friend["has_name"]) == ("Someone", False)
    assert kate.email not in str(friend)
