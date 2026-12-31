"""Row 166: who the bell tells about replies to comments and reactions on them."""

from __future__ import annotations

import pytest
from sqlalchemy import delete

from app.models import CommentMention, DiaryPermission, EntryTag
from tests.integration.talk_helpers import (
    ago,
    auth,
    comment,
    make_family,
    react,
    react_to,
    share,
)


@pytest.fixture
async def f(client, db_session):
    return await make_family(db_session)


async def lines(client, who) -> list[tuple]:
    """(kind, names, comment) of each line, newest first. The number on the bell must agree."""
    headers = auth(who)
    r = await client.get("/v1/bell", headers=headers)
    assert r.status_code == 200, r.text
    found = r.json()["notices"]
    new = (await client.get("/v1/feed/summary", headers=headers)).json()["new_notices"]
    assert new == len([n for n in found if n["is_new"]])
    return [(n["kind"], n["names"], n["comment_id"]) for n in found]


async def test_who_hears_about_a_reply(client, db_session, f):
    """Mary commented, Joe asked under it, Sam (the owner) answers. Ana wrote something else."""
    joe = f.eve
    joe.display_name = "Joe"
    await share(db_session, f.diary, joe)
    marys = await comment(db_session, f.entry, f.mary, at=ago(hours=5))
    await comment(db_session, f.entry, f.ana, at=ago(hours=6))
    asks = await comment(db_session, f.entry, joe, "Where?", at=ago(hours=3), to=marys)
    answers = await comment(db_session, f.entry, f.owner, "The lake", at=ago(hours=1), to=marys)

    assert await lines(client, f.mary) == [
        ("replied", ["Sam"], str(answers.id)),
        ("replied", ["Joe"], str(asks.id)),
    ]
    assert await lines(client, joe) == [("also_replied", ["Sam"], str(answers.id))]
    assert (await lines(client, f.owner))[0] == ("reply", ["Joe"], str(asks.id))
    # Not hers, and she wrote nothing under it: only Mary's comment.
    assert await lines(client, f.ana) == [("also_commented", ["Mary"], str(marys.id))]


async def test_the_owners_own_comment(client, db_session, f):
    owners = await comment(db_session, f.entry, f.owner, at=ago(hours=3))
    under = await comment(db_session, f.entry, f.mary, at=ago(hours=2), to=owners)
    await comment(db_session, f.entry, f.owner, at=ago(hours=1), to=owners)
    assert await lines(client, f.owner) == [("replied", ["Mary"], str(under.id))]


async def test_a_mention_in_a_reply_is_one_line(client, db_session, f):
    marys = await comment(db_session, f.entry, f.mary, at=ago(hours=3))
    under = await comment(db_session, f.entry, f.ana, "@Mary yes", to=marys)
    db_session.add(CommentMention(comment_id=under.id, user_id=f.mary.id, name="Mary"))
    await db_session.commit()
    assert await lines(client, f.mary) == [("mentioned", ["Ana"], str(under.id))]


async def test_reactions_on_a_comment_tell_its_writer_only(client, db_session, f):
    marys = await comment(db_session, f.entry, f.mary, at=ago(hours=5))
    under = await comment(db_session, f.entry, f.ana, at=ago(hours=4), to=marys)
    await react_to(db_session, marys, f.owner, "love", at=ago(hours=3))
    await react_to(db_session, marys, f.ana, "like", at=ago(hours=2))
    await react_to(db_session, marys, f.mary, "yay", at=ago(hours=1))  # her own
    await react_to(db_session, under, f.owner, "laugh", at=ago(minutes=5))
    r = await client.get("/v1/bell", headers=auth(f.mary))
    told = [n for n in r.json()["notices"] if n["kind"] == "comment_reactions"]
    assert [(n["names"], n["reactions"], n["comment_id"]) for n in told] == [
        (["Ana", "Sam"], ["like", "love"], str(marys.id))
    ]
    assert ("comment_reactions", ["Sam"], str(under.id)) in await lines(client, f.ana)
    assert "comment_reactions" not in {kind for kind, *_ in await lines(client, f.owner)}


async def test_a_tagged_friend_hears_while_tagged(client, db_session, f):
    db_session.add(EntryTag(entry_id=f.entry.id, user_id=f.eve.id, tagged_by_user_id=f.owner.id))
    await db_session.commit()
    eves = await comment(db_session, f.entry, f.eve, at=ago(hours=3))
    under = await comment(db_session, f.entry, f.mary, to=eves)
    await react_to(db_session, eves, f.mary)
    r = await client.get("/v1/bell", headers=auth(f.eve))
    told = [n for n in r.json()["notices"] if n["comment_id"]]
    assert {n["kind"] for n in told} == {"replied", "comment_reactions"}
    assert {(n["diary_id"], n["diary_name"]) for n in told} == {(None, None)}
    assert str(under.id) in {n["comment_id"] for n in told}
    await db_session.execute(delete(EntryTag))
    await db_session.commit()
    assert await lines(client, f.eve) == []


@pytest.mark.parametrize("closed", ["left", "just_us", "trash"])
async def test_nothing_where_they_cannot_look_any_more(client, db_session, f, closed):
    marys = await comment(db_session, f.entry, f.mary, at=ago(hours=3))
    await comment(db_session, f.entry, f.owner, to=marys)
    await react_to(db_session, marys, f.owner)
    assert len(await lines(client, f.mary)) == 2
    if closed == "left":
        await db_session.execute(
            delete(DiaryPermission).where(DiaryPermission.user_id == f.mary.id)
        )
    elif closed == "just_us":
        f.entry.status = "just_us"
    else:
        f.entry.deleted_at = ago(minutes=1)
    await db_session.commit()
    assert await lines(client, f.mary) == []


async def test_each_setting_stops_its_own(client, db_session, f):
    marys = await comment(db_session, f.entry, f.mary, at=ago(hours=3))
    await comment(db_session, f.entry, f.owner, to=marys)
    await react_to(db_session, marys, f.owner)
    f.mary.notify_comments = False
    await db_session.commit()
    assert [kind for kind, *_ in await lines(client, f.mary)] == ["comment_reactions"]
    f.mary.notify_comments, f.mary.notify_reactions = True, False
    await db_session.commit()
    assert [kind for kind, *_ in await lines(client, f.mary)] == ["replied"]


async def test_changing_a_reaction_is_not_new_again(client, db_session, f):
    marys = await comment(db_session, f.entry, f.mary, at=ago(hours=3))
    await react_to(db_session, marys, f.ana, at=ago(hours=2))
    f.mary.bell_seen_at = ago(hours=1)
    await db_session.commit()
    url = f"/v1/entries/{f.entry.id}/comments/{marys.id}/reaction"
    await client.put(url, json={"kind": "yay"}, headers=auth(f.ana))
    r = await client.get("/v1/bell", headers=auth(f.mary))
    assert [(n["reactions"], n["is_new"]) for n in r.json()["notices"]] == [(["yay"], False)]


async def test_the_marks_count_replies_and_reactions_on_the_owners_comments(client, db_session, f):
    """New on the diary's entries (row 155): a reaction on somebody else's comment isn't."""
    marys = await comment(db_session, f.entry, f.mary, at=ago(hours=5))
    owners = await comment(db_session, f.entry, f.owner, at=ago(hours=4), to=marys)
    await comment(db_session, f.entry, f.ana, at=ago(hours=3), to=marys)
    await react(db_session, f.entry, f.mary, at=ago(hours=2))
    await react_to(db_session, owners, f.mary, at=ago(minutes=30))
    await react_to(db_session, marys, f.ana, at=ago(minutes=20))
    new = f"/v1/diaries/{f.diary.id}/talk/new"
    (entry,) = (await client.get(new, headers=auth(f.owner))).json()["entries"]
    assert (entry["comments"], entry["reactions"]) == (2, 2)

    talk = f"/v1/entries/{f.entry.id}/talk"
    seen = (await client.get(talk, headers=auth(f.owner))).json()["as_of"]
    await client.post(f"{talk}/seen", json={"up_to": seen}, headers=auth(f.owner))
    assert (await client.get(new, headers=auth(f.owner))).json()["entries"] == []
