"""Row 151: @ in comments. Whom somebody is offered, what a mention opens, and who is told."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.models import CommentMention, DiaryPermission, EntryComment, EntryTag, User
from app.services import friends
from tests.fixtures.factories import make_user
from tests.integration.talk_helpers import auth, comment, make_family, share

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def f(client, db_session):
    """Sam's diary with Mary and Ana reading and Uma editing. Eve is a friend of Sam and Uma, Leo
    of Mary; neither is in the diary."""
    f = await make_family(db_session)
    f.uma = await make_user(db_session, display_name="Uma")
    f.leo = await make_user(db_session, display_name="Leo")
    await share(db_session, f.diary, f.uma, "editor")
    for one, other in ((f.owner, f.eve), (f.uma, f.eve), (f.uma, f.ana), (f.mary, f.leo)):
        await friends.make_friends(db_session, one.id, other.id)
    await db_session.commit()
    return f


async def offered(client, f, who) -> dict[str, bool]:
    """Name -> would picking them open the entry to them?"""
    r = await client.get(f"/v1/entries/{f.entry.id}/mentionable", headers=auth(who))
    assert r.status_code == 200, r.text
    return {p["name"]: p["opens"] for p in r.json()}


async def say(client, f, who, body, *people, opens=False):
    picks = [{"user_id": str(p.id), "opens": opens} for p in people]
    return await client.post(
        f"/v1/entries/{f.entry.id}/comments",
        json={"body": body, "mentions": picks},
        headers=auth(who),
    )


async def bell(client, who) -> list[tuple[str, str]]:
    r = await client.get("/v1/bell", headers=auth(who))
    lines = [(n["kind"], n["names"][0]) for n in r.json()["notices"]]
    count = (await client.get("/v1/feed/summary", headers=auth(who))).json()["new_notices"]
    assert count == len(lines)  # nobody here has opened their bell
    return lines


async def nothing_saved(db, f) -> bool:
    comments = await db.scalar(select(func.count()).select_from(EntryComment))
    tags = await db.scalar(select(func.count()).select_from(EntryTag))
    return (comments, tags) == (0, 0)


# --- who is offered -----------------------------------------------------------------------


async def test_the_owner_is_offered_the_diary_and_their_friends(client, f):
    assert await offered(client, f, f.owner) == {
        "Ana": False,
        "Mary": False,
        "Uma": False,
        "Eve": True,
    }


async def test_a_reader_is_offered_only_names_they_see_there_already(client, db_session, f):
    assert await offered(client, f, f.mary) == {"Sam": False}  # not Leo, nor who else reads it
    await comment(db_session, f.entry, f.ana)
    assert await offered(client, f, f.mary) == {"Sam": False, "Ana": False}


async def test_an_editor_is_offered_their_own_friends_too(client, f):
    assert await offered(client, f, f.uma) == {"Sam": False, "Ana": False, "Eve": True}


async def test_a_tagged_friend_learns_no_new_name(client, db_session, f):
    db_session.add(EntryTag(entry_id=f.entry.id, user_id=f.eve.id, tagged_by_user_id=f.owner.id))
    await db_session.commit()
    assert await offered(client, f, f.eve) == {"Sam": False}
    assert (await offered(client, f, f.mary))["Eve"] is False


async def test_just_for_us_offers_only_who_can_see_it(client, db_session, f):
    await comment(db_session, f.entry, f.ana)
    f.entry.status = "just_us"
    await db_session.commit()
    assert await offered(client, f, f.owner) == {"Uma": False}
    assert await offered(client, f, f.uma) == {"Sam": False}


async def test_not_somebody_without_a_name_or_leaving(client, db_session, f):
    from datetime import UTC, datetime

    f.ana.display_name = None
    f.mary.deleted_at = datetime.now(UTC)
    await db_session.commit()
    assert await offered(client, f, f.owner) == {"Uma": False, "Eve": True}


async def test_an_outsider_gets_404(client, f):
    r = await client.get(f"/v1/entries/{f.entry.id}/mentionable", headers=auth(f.eve))
    assert r.status_code == 404


# --- sending ------------------------------------------------------------------------------


async def test_the_name_is_kept_as_it_was_written(client, db_session, f):
    r = await say(client, f, f.owner, "Ask Mary!", f.mary)
    assert r.status_code == 201, r.text
    assert r.json()["mentions"] == ["Mary"]
    f.mary.display_name = "Mary Ann"
    await db_session.commit()
    talk = (await client.get(f"/v1/entries/{f.entry.id}/talk", headers=auth(f.ana))).json()
    assert [(c["body"], c["mentions"]) for c in talk["comments"]] == [("Ask Mary!", ["Mary"])]


async def test_a_friend_from_outside_is_tagged_in_the_entry(client, f):
    assert (await say(client, f, f.owner, "Eve dug it", f.eve, opens=True)).status_code == 201
    entry = await client.get(f"/v1/entries/{f.entry.id}", headers=auth(f.eve))
    assert entry.status_code == 200
    assert [p["name"] for p in entry.json()["tags"]] == ["Eve"]


async def test_it_opens_to_nobody_without_saying_so_first(client, db_session, f):
    r = await say(client, f, f.owner, "Eve dug it", f.eve, opens=False)
    assert (r.status_code, r.json()["error"]["message"]) == (409, "mentions_changed")
    assert await nothing_saved(db_session, f)


@pytest.mark.parametrize("opens", [True, False])
async def test_a_reader_opens_it_to_nobody(client, db_session, f, opens):
    r = await say(client, f, f.mary, "Leo, look", f.leo, opens=opens)
    assert r.status_code == 409
    assert await nothing_saved(db_session, f)
    out = await client.get(f"/v1/entries/{f.entry.id}", headers=auth(f.leo))
    assert out.status_code == 404


async def test_not_once_it_is_just_for_us(client, db_session, f):
    f.entry.status = "just_us"
    await db_session.commit()
    assert (await say(client, f, f.owner, "Eve dug it", f.eve, opens=True)).status_code == 409
    assert await nothing_saved(db_session, f)


async def test_at_most_ten_and_each_once(client, f):
    assert (await say(client, f, f.owner, "Mary Mary", f.mary, f.mary)).json()["mentions"] == [
        "Mary"
    ]
    assert (await say(client, f, f.owner, "x", *[f.mary] * 11)).status_code == 422


async def test_deleting_the_comment_takes_the_mentions(client, db_session, f):
    made = (await say(client, f, f.owner, "Mary", f.mary)).json()
    url = f"/v1/entries/{f.entry.id}/comments/{made['id']}"
    assert (await client.delete(url, headers=auth(f.owner))).status_code == 204
    assert await db_session.scalar(select(func.count()).select_from(CommentMention)) == 0
    assert await bell(client, f.mary) == []


# --- the bell -----------------------------------------------------------------------------


async def test_the_mentioned_person_is_told_and_nobody_else(client, f):
    await say(client, f, f.owner, "Ask Mary!", f.mary)
    assert await bell(client, f.mary) == [("mentioned", "Sam")]
    assert await bell(client, f.ana) == []


async def test_one_line_for_one_comment(client, db_session, f):
    """Sam owns the diary and Ana has commented: each would hear of it anyway."""
    await comment(db_session, f.entry, f.ana)
    await say(client, f, f.mary, "Sam and Ana!", f.owner, f.ana)
    assert await bell(client, f.ana) == [("mentioned", "Mary")]
    assert await bell(client, f.owner) == [("mentioned", "Mary"), ("comment", "Ana")]


async def test_a_new_tag_is_told_once(client, f):
    await say(client, f, f.uma, "Eve dug it", f.eve, opens=True)
    assert await bell(client, f.eve) == [("tagged", "Uma")]
    assert sorted(await bell(client, f.owner)) == [("comment", "Uma"), ("tagged_friend", "Uma")]
    await say(client, f, f.uma, "Eve?", f.eve)
    assert sorted(await bell(client, f.eve)) == [("mentioned", "Uma"), ("tagged", "Uma")]


@pytest.mark.parametrize("how", ["left", "switched off", "just us"])
async def test_the_line_goes(client, db_session, f, how):
    await say(client, f, f.owner, "Ask Mary!", f.mary)
    if how == "left":
        member = DiaryPermission.user_id == f.mary.id
        await db_session.delete(await db_session.scalar(select(DiaryPermission).where(member)))
    elif how == "switched off":
        (await db_session.get(User, f.mary.id)).notify_comments = False
    else:
        f.entry.status = "just_us"
    await db_session.commit()
    assert await bell(client, f.mary) == []
