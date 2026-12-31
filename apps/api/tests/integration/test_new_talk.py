"""Row 155: which entries of your own diary have comments or reactions you haven't seen."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.models import Entry, EntryTalkView
from tests.fixtures.factories import make_diary, make_user
from tests.integration.talk_helpers import (
    ago,
    auth,
    comment,
    make_family,
    published,
    react,
)


@pytest.fixture
async def f(client, db_session):
    return await make_family(db_session)


async def _new(client, who, diary) -> list[tuple]:
    r = await client.get(f"/v1/diaries/{diary.id}/talk/new", headers=auth(who))
    assert r.status_code == 200, r.text
    return [(e["title"], e["comments"], e["reactions"]) for e in r.json()["entries"]]


async def _card(client, who) -> tuple:
    d = (await client.get("/v1/diaries", headers=auth(who))).json()[0]
    return d["new_comments"], d["new_reactions"]


async def _open(client, who, entry) -> str | None:
    """What the entry's page does: load the comments, then say they were seen."""
    r = await client.get(f"/v1/entries/{entry.id}/talk", headers=auth(who))
    as_of = r.json()["as_of"]
    if as_of is not None:
        await _seen(client, who, f"entries/{entry.id}", as_of)
    return as_of


async def _seen(client, who, what: str, up_to) -> None:
    up_to = up_to if isinstance(up_to, str) else up_to.isoformat()
    r = await client.post(f"/v1/{what}/talk/seen", json={"up_to": up_to}, headers=auth(who))
    assert r.status_code == 204, r.text


async def test_opening_one_entry_clears_only_that_one(client, db_session, f):
    zoo = await published(db_session, f.diary, title="Day at the zoo")
    await comment(db_session, f.entry, f.mary, at=ago(hours=3))
    await comment(db_session, zoo, f.mary, at=ago(hours=2))
    await comment(db_session, zoo, f.ana, at=ago(hours=1))
    await react(db_session, f.entry, f.ana, at=ago(minutes=5))
    # Newest first: the reaction is the latest thing said.
    assert await _new(client, f.owner, f.diary) == [
        ("Swings at Maple Park", 1, 1),
        ("Day at the zoo", 2, 0),
    ]
    assert await _card(client, f.owner) == (3, 1)

    # Opening the diary doesn't clear anything.
    r = await client.post(f"/v1/diaries/{f.diary.id}/entries/seen", headers=auth(f.owner))
    assert r.status_code == 204
    assert await _card(client, f.owner) == (3, 1)

    await _open(client, f.owner, zoo)
    assert await _new(client, f.owner, f.diary) == [("Swings at Maple Park", 1, 1)]
    assert await _card(client, f.owner) == (1, 1)

    await comment(db_session, zoo, f.mary)
    assert await _new(client, f.owner, f.diary) == [
        ("Day at the zoo", 1, 0),
        ("Swings at Maple Park", 1, 1),
    ]


async def test_mark_all_as_seen(client, db_session, f):
    zoo = await published(db_session, f.diary, title="Day at the zoo")
    await comment(db_session, f.entry, f.mary, at=ago(hours=3))
    await react(db_session, zoo, f.mary, at=ago(hours=2))
    r = await client.get(f"/v1/diaries/{f.diary.id}/talk/new", headers=auth(f.owner))
    await comment(db_session, zoo, f.ana)  # after the page was loaded
    await _seen(client, f.owner, f"diaries/{f.diary.id}", r.json()["as_of"])
    assert await _new(client, f.owner, f.diary) == [("Day at the zoo", 1, 0)]
    assert await _card(client, f.owner) == (1, 0)


async def test_a_comment_after_the_page_loaded_stays_new(client, db_session, f):
    await comment(db_session, f.entry, f.mary, at=ago(hours=1))
    r = await client.get(f"/v1/entries/{f.entry.id}/talk", headers=auth(f.owner))
    await comment(db_session, f.entry, f.ana)
    await _seen(client, f.owner, f"entries/{f.entry.id}", r.json()["as_of"])
    assert await _new(client, f.owner, f.diary) == [("Swings at Maple Park", 1, 0)]


@pytest.mark.parametrize("said", [comment, react])
@pytest.mark.parametrize("what", ["entries", "diaries"])
async def test_one_still_being_saved_while_the_page_loads_stays_new(
    client, db_session, f, what, said
):
    """Its time is when saving began, so it can be from before the page was loaded."""
    await comment(db_session, f.entry, f.mary, at=ago(hours=1))
    path = f"{what}/{f.entry.id if what == 'entries' else f.diary.id}"
    page = f"/v1/{path}/talk" + ("/new" if what == "diaries" else "")
    r = await client.get(page, headers=auth(f.owner))
    await said(db_session, f.entry, f.ana, at=ago(seconds=30))
    await _seen(client, f.owner, path, r.json()["as_of"])
    new = await _new(client, f.owner, f.diary)
    assert new == [("Swings at Maple Park", int(said is comment), int(said is react))]


async def test_nothing_said_yet_has_no_time(client, f):
    for page in (f"entries/{f.entry.id}/talk", f"diaries/{f.diary.id}/talk/new"):
        r = await client.get(f"/v1/{page}", headers=auth(f.owner))
        assert r.json()["as_of"] is None


@pytest.mark.parametrize("what", ["entries", "diaries"])
async def test_the_time_never_goes_back_and_never_ahead(client, db_session, f, what):
    path = f"{what}/{f.entry.id if what == 'entries' else f.diary.id}"
    await comment(db_session, f.entry, f.mary, at=ago(hours=1))
    await _seen(client, f.owner, path, datetime.now(UTC) + timedelta(days=365))
    assert await _new(client, f.owner, f.diary) == []
    await _seen(client, f.owner, path, ago(days=2))
    assert await _new(client, f.owner, f.diary) == []
    await comment(db_session, f.entry, f.mary)
    assert await _new(client, f.owner, f.diary) == [("Swings at Maple Park", 1, 0)]


async def test_what_you_saw_before_the_release_is_not_new(client, db_session, f):
    await comment(db_session, f.entry, f.mary, at=ago(days=2))
    f.diary.talk_seen_at = ago(days=1)  # the last time the diary was opened, until now
    await db_session.commit()
    assert await _new(client, f.owner, f.diary) == []
    await comment(db_session, f.entry, f.mary, at=ago(hours=1))
    assert await _new(client, f.owner, f.diary) == [("Swings at Maple Park", 1, 0)]


async def test_what_is_not_news(client, db_session, f):
    await comment(db_session, f.entry, f.owner)  # their own
    await react(db_session, f.entry, f.owner)
    gone = await published(db_session, f.diary, title="In the trash")
    draft = await published(db_session, f.diary, title="Back to draft")
    for entry in (gone, draft):
        await comment(db_session, entry, f.mary)
    (await db_session.get(Entry, gone.id)).deleted_at = datetime.now(UTC)
    (await db_session.get(Entry, draft.id)).status = "draft"
    other = await make_diary(db_session, f.owner, name="Leo's Diary")
    elsewhere = await published(db_session, other, title="Another diary")
    await comment(db_session, elsewhere, f.mary)
    await db_session.commit()
    assert await _new(client, f.owner, f.diary) == []
    assert await _new(client, f.owner, other) == [("Another diary", 1, 0)]


@pytest.mark.parametrize(
    ("off", "left"), [("notify_comments", (0, 1)), ("notify_reactions", (1, 0))]
)
async def test_a_kind_without_notices_is_not_marked(client, db_session, f, off, left):
    await comment(db_session, f.entry, f.mary)
    await react(db_session, f.entry, f.mary)
    await client.patch("/v1/auth/me", json={off: False}, headers=auth(f.owner))
    assert await _new(client, f.owner, f.diary) == [("Swings at Maple Park", *left)]


async def test_only_for_the_owner(client, db_session, f):
    await comment(db_session, f.entry, f.ana)
    assert await _new(client, f.mary, f.diary) == []
    assert await _open(client, f.mary, f.entry) is None
    await _seen(client, f.mary, f"entries/{f.entry.id}", datetime.now(UTC))
    await _seen(client, f.mary, f"diaries/{f.diary.id}", datetime.now(UTC))
    assert (await db_session.scalars(select(EntryTalkView))).all() == []
    assert await _new(client, f.owner, f.diary) == [("Swings at Maple Park", 1, 0)]


async def test_nothing_for_an_outsider_or_signed_out(client, f):
    now = {"up_to": datetime.now(UTC).isoformat()}
    paths = [f"/v1/diaries/{f.diary.id}/talk/seen", f"/v1/entries/{f.entry.id}/talk/seen"]
    new = f"/v1/diaries/{f.diary.id}/talk/new"
    assert (await client.get(new)).status_code == 401
    assert (await client.get(new, headers=auth(f.eve))).status_code == 404
    for path in paths:
        assert (await client.post(path, json=now)).status_code == 401
        assert (await client.post(path, json=now, headers=auth(f.eve))).status_code == 404


async def test_earlier_comments_do_not_say_when(client, db_session, f):
    first = await comment(db_session, f.entry, f.mary)
    r = await client.get(
        f"/v1/entries/{f.entry.id}/talk",
        params={"before": f"{ago(days=0).isoformat()}~{first.id}"},
        headers=auth(f.owner),
    )
    assert len(r.json()["comments"]) == 1 and r.json()["as_of"] is None


async def test_it_goes_with_the_entry_and_the_person(db_session, f):
    from sqlalchemy import delete

    from app.models import User

    someone = await make_user(db_session)
    for user in (f.owner, someone):
        db_session.add(
            EntryTalkView(user_id=user.id, entry_id=f.entry.id, seen_at=datetime.now(UTC))
        )
    await db_session.commit()
    await db_session.execute(delete(User).where(User.id == someone.id))
    assert len((await db_session.scalars(select(EntryTalkView.user_id))).all()) == 1
    await db_session.execute(delete(Entry).where(Entry.id == f.entry.id))
    assert (await db_session.scalars(select(EntryTalkView.user_id))).all() == []
