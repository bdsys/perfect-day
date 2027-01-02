"""Row 122: who hears about which comments and reactions, for how long, and what clears it."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import delete, event, update

from app.models import DiaryPermission, EntryComment, User
from tests.fixtures.factories import make_diary, make_entry, make_user, mark_due_for_hard_delete
from tests.integration.talk_helpers import (
    ago,
    auth,
    comment,
    make_family,
    published,
    react,
    share,
)


@pytest.fixture
async def f(client, db_session):
    return await make_family(db_session)


async def _bell(client, who) -> list[dict]:
    r = await client.get("/v1/bell", headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()["notices"]


async def _new(client, who) -> int:
    r = await client.get("/v1/feed/summary", headers=auth(who))
    return r.json()["new_notices"]


async def _card(client, who) -> tuple:
    diaries = (await client.get("/v1/diaries", headers=auth(who))).json()
    return diaries[0].get("new_comments"), diaries[0].get("new_reactions")


async def test_needs_sign_in(client):
    assert (await client.get("/v1/bell")).status_code == 401
    r = await client.post("/v1/bell/seen", json={"up_to": ago().isoformat()})
    assert r.status_code == 401


async def test_the_owner_hears_about_comments_and_reactions(client, db_session, f):
    await react(db_session, f.entry, f.mary, "laugh", at=ago(hours=5))
    marys = await comment(db_session, f.entry, f.mary, at=ago(hours=4))
    await react(db_session, f.entry, f.ana, "love", at=ago(hours=3))
    anas = await comment(db_session, f.entry, f.ana, "Library?", at=ago(hours=2))

    notices = await _bell(client, f.owner)
    same = {
        "entry_id": str(f.entry.id),
        "entry_title": "Swings at Maple Park",
        "diary_id": str(f.diary.id),
        "diary_name": "Nora's Diary",
        "drafts": 0,
        "special_day": None,
        "photos": 0,
        "shares_at": None,
        "people": 0,
        "entries": 0,
        "can_come_back": False,
        "page_title": None,
        "page_path": None,
        "comment_id": None,
        "is_new": True,
    }
    assert [{k: v for k, v in n.items() if k != "at"} for n in notices] == [
        {"kind": "comment", "names": ["Ana"], "reactions": [], **same, "comment_id": str(anas.id)},
        # One line for the entry, as new as its newest reaction; newest person first.
        {"kind": "reactions", "names": ["Ana", "Mary"], "reactions": ["love", "laugh"], **same},
        {"kind": "comment", "names": ["Mary"], "reactions": [], **same}
        | {"comment_id": str(marys.id)},
    ]
    assert [n["at"] for n in notices] == sorted((n["at"] for n in notices), reverse=True)
    assert await _new(client, f.owner) == 3
    assert await _card(client, f.owner) == (2, 2)


async def test_two_people_with_the_same_reaction_show_it_once(client, db_session, f):
    await react(db_session, f.entry, f.mary, "love")
    await react(db_session, f.entry, f.ana, "love")
    [notice] = await _bell(client, f.owner)
    assert notice["reactions"] == ["love"]


async def test_nobody_hears_about_themselves(client, db_session, f):
    await comment(db_session, f.entry, f.owner)
    await react(db_session, f.entry, f.owner)
    assert await _bell(client, f.owner) == []
    assert await _new(client, f.owner) == 0
    assert await _card(client, f.owner) == (0, 0)


async def test_an_earlier_commenter_hears_about_later_comments_only(client, db_session, f):
    await comment(db_session, f.entry, f.owner, "Before", at=ago(hours=5))
    mine = await comment(db_session, f.entry, f.mary, at=ago(hours=4))
    await comment(db_session, f.entry, f.mary, "And again", at=ago(hours=3))
    await comment(db_session, f.entry, f.ana, at=ago(hours=2))
    await comment(db_session, f.entry, f.owner, at=ago(hours=1))
    await react(db_session, f.entry, f.ana)

    notices = await _bell(client, f.mary)
    assert [(n["kind"], n["names"]) for n in notices] == [
        ("also_commented", ["Sam"]),
        ("also_commented", ["Ana"]),
    ]
    assert await _new(client, f.mary) == 2

    # Counted from the first comment of hers that is still there; with none left, nothing.
    await db_session.delete(mine)
    await db_session.commit()
    assert len(await _bell(client, f.mary)) == 2
    await db_session.execute(delete(EntryComment).where(EntryComment.user_id == f.mary.id))
    await db_session.commit()
    assert await _bell(client, f.mary) == []


async def test_a_member_who_only_reacted_hears_nothing(client, db_session, f):
    await react(db_session, f.entry, f.mary, at=ago(hours=2))
    await comment(db_session, f.entry, f.ana)
    await react(db_session, f.entry, f.ana)
    assert await _bell(client, f.mary) == []
    assert await _new(client, f.mary) == 0


async def test_changing_a_reaction_is_not_new_again(client, db_session, f):
    await react(db_session, f.entry, f.mary, "love", at=ago(minutes=5))
    r = await client.post("/v1/bell/seen", json={"up_to": ago().isoformat()}, headers=auth(f.owner))
    assert r.status_code == 204
    for kind in ("laugh", "love", "cry"):
        url = f"/v1/entries/{f.entry.id}/reaction"
        await client.put(url, json={"kind": kind}, headers=auth(f.mary))
    assert await _new(client, f.owner) == 0
    [notice] = await _bell(client, f.owner)
    assert (notice["reactions"], notice["is_new"]) == (["cry"], False)


async def test_what_is_gone_leaves_the_bell(client, db_session, f):
    written = await comment(db_session, f.entry, f.mary)
    await react(db_session, f.entry, f.mary)
    assert await _new(client, f.owner) == 2

    r = await client.delete(f"/v1/entries/{f.entry.id}/reaction", headers=auth(f.mary))
    assert [n["kind"] for n in await _bell(client, f.owner)] == ["comment"]

    await client.post(f"/v1/entries/{f.entry.id}/unpublish", headers=auth(f.owner))
    assert await _bell(client, f.owner) == []
    assert await _card(client, f.owner) == (0, 0)
    await client.post(f"/v1/entries/{f.entry.id}/publish", headers=auth(f.owner))
    assert await _new(client, f.owner) == 1

    f.diary.deleted_at = ago()
    await db_session.commit()
    assert await _bell(client, f.owner) == []
    f.diary.deleted_at = None
    await db_session.commit()

    r = await client.delete(
        f"/v1/entries/{f.entry.id}/comments/{written.id}", headers=auth(f.mary)
    )
    assert r.status_code == 204
    assert await _bell(client, f.owner) == []
    assert await _new(client, f.owner) == 0


async def test_a_removed_member_hears_nothing_and_can_come_back(client, db_session, f):
    written = await comment(db_session, f.entry, f.mary, at=ago(hours=2))
    await comment(db_session, f.entry, f.ana, at=ago(hours=1))
    assert len(await _bell(client, f.mary)) == 1

    await db_session.execute(delete(DiaryPermission).where(DiaryPermission.user_id == f.mary.id))
    await db_session.commit()
    assert await _bell(client, f.mary) == []
    assert await _new(client, f.mary) == 0

    await share(db_session, f.diary, f.mary)
    assert len(await _bell(client, f.mary)) == 1
    r = await client.delete(
        f"/v1/entries/{f.entry.id}/comments/{written.id}", headers=auth(f.mary)
    )
    assert r.status_code == 204


async def test_thirty_days_and_fifty_lines(client, db_session, f):
    await comment(db_session, f.entry, f.mary, at=ago(days=31))
    await react(db_session, f.entry, f.mary, at=ago(days=31))
    assert await _bell(client, f.owner) == []
    assert await _new(client, f.owner) == 0

    start = ago(days=29)
    db_session.add_all(
        EntryComment(
            entry_id=f.entry.id,
            user_id=f.mary.id,
            body=f"c{i}",
            created_at=start + timedelta(minutes=i),
        )
        for i in range(60)
    )
    await db_session.commit()
    await react(db_session, f.entry, f.ana)
    notices = await _bell(client, f.owner)
    assert len(notices) == 50
    assert notices[0]["kind"] == "reactions"  # the newest of both kinds


async def test_seen_clears_up_to_what_was_shown(client, db_session, f):
    await comment(db_session, f.entry, f.mary)
    r = await client.get("/v1/bell", headers=auth(f.owner))
    as_of = r.json()["as_of"]
    await comment(db_session, f.entry, f.ana)  # while the list is open

    async def seen(up_to: str) -> None:
        r = await client.post("/v1/bell/seen", json={"up_to": up_to}, headers=auth(f.owner))
        assert r.status_code == 204

    await seen(as_of)
    assert await _new(client, f.owner) == 1
    assert [n["is_new"] for n in await _bell(client, f.owner)] == [True, False]
    await seen(ago(days=2).isoformat())  # another device, late: never moves back
    assert await _new(client, f.owner) == 1

    await seen((ago() + timedelta(days=9)).isoformat())  # a phone with a wrong clock
    assert await _new(client, f.owner) == 0
    await comment(db_session, f.entry, f.ana)
    assert await _new(client, f.owner) == 1


async def test_a_new_owner_hears_nothing_from_before(client, db_session, f):
    from app.workers.hard_delete import hard_delete_user

    await comment(db_session, f.entry, f.ana, at=ago(hours=2))
    await react(db_session, f.entry, f.ana, at=ago(hours=2))
    owner_id, mary_id = f.owner.id, f.mary.id
    mary, ana, entry = f.mary, f.ana, f.entry
    f.diary.handover_to_user_id = mary_id
    await mark_due_for_hard_delete(db_session, f.owner)
    await hard_delete_user(owner_id)
    db_session.expire_all()
    for row in (mary, ana, entry):
        await db_session.refresh(row)

    assert await _bell(client, mary) == []
    assert await _card(client, mary) == (0, 0)
    await comment(db_session, entry, ana)
    assert [n["kind"] for n in await _bell(client, mary)] == ["comment"]
    assert await _card(client, mary) == (1, 0)


@pytest.mark.parametrize(
    ("off", "kinds", "new", "card"),
    [
        ("notify_comments", ["reactions"], 1, (0, 1)),
        ("notify_reactions", ["comment"], 1, (1, 0)),
    ],
)
async def test_each_setting_stops_its_own_kind(client, db_session, f, off, kinds, new, card):
    await comment(db_session, f.entry, f.mary)
    await react(db_session, f.entry, f.mary)
    r = await client.patch("/v1/auth/me", json={off: False}, headers=auth(f.owner))
    assert r.status_code == 200
    assert [n["kind"] for n in await _bell(client, f.owner)] == kinds
    assert await _new(client, f.owner) == new
    assert await _card(client, f.owner) == card
    # The comments and reactions themselves still show.
    talk = (await client.get(f"/v1/entries/{f.entry.id}/talk", headers=auth(f.owner))).json()
    assert (len(talk["comments"]), len(talk["reactions"])) == (1, 1)


async def test_comments_off_stops_replies_for_a_member(client, db_session, f):
    await comment(db_session, f.entry, f.mary, at=ago(hours=1))
    await comment(db_session, f.entry, f.ana)
    await client.patch("/v1/auth/me", json={"notify_comments": False}, headers=auth(f.mary))
    assert await _bell(client, f.mary) == []
    assert await _new(client, f.mary) == 0


async def test_the_diary_card_and_the_bell_have_their_own_times(client, db_session, f):
    await comment(db_session, f.entry, f.mary)
    await react(db_session, f.entry, f.mary)
    assert await _card(client, f.mary) == (None, None)

    # Opening the diary clears neither (row 155): only opening the entry does.
    url = f"/v1/diaries/{f.diary.id}/entries/seen"
    for who in (f.mary, f.owner):
        assert (await client.post(url, headers=auth(who))).status_code == 204
    assert await _card(client, f.owner) == (1, 1)

    url = f"/v1/entries/{f.entry.id}/talk"
    as_of = (await client.get(url, headers=auth(f.owner))).json()["as_of"]
    r = await client.post(f"{url}/seen", json={"up_to": as_of}, headers=auth(f.owner))
    assert r.status_code == 204
    assert await _card(client, f.owner) == (0, 0)
    assert await _new(client, f.owner) == 2  # the bell has its own
    await comment(db_session, f.entry, f.ana)
    assert await _card(client, f.owner) == (1, 0)


async def test_no_email_and_no_comment_text_in_the_bell(client, db_session, f):
    await db_session.execute(update(User).where(User.id == f.mary.id).values(display_name=None))
    await db_session.commit()
    await comment(db_session, f.entry, f.mary, "SECRETWORDS")
    await react(db_session, f.entry, f.mary)
    r = await client.get("/v1/bell", headers=auth(f.owner))
    assert [n["names"] for n in r.json()["notices"]] == [["Someone"], ["Someone"]]
    assert "@" not in r.text and "SECRETWORDS" not in r.text


async def test_an_entry_without_a_title(client, db_session, f):
    untitled = await published(db_session, f.diary, title=None)
    await comment(db_session, untitled, f.mary)
    assert (await _bell(client, f.owner))[0]["entry_title"] is None


async def test_the_feed_and_the_list_show_counts(client, db_session, f):
    quiet = await published(db_session, f.diary, title="Quiet")
    await comment(db_session, f.entry, f.mary)
    await comment(db_session, f.entry, f.ana)
    await react(db_session, f.entry, f.ana, "laugh")

    cards = (await client.get("/v1/feed", headers=auth(f.mary))).json()["entries"]
    by_id = {c["id"]: (c["reactions"], c["comment_count"]) for c in cards}
    assert by_id == {
        str(f.entry.id): ([{"kind": "laugh", "name": "Ana", "mine": False}], 2),
        str(quiet.id): ([], 0),
    }

    url = f"/v1/diaries/{f.diary.id}/entries"
    await client.post(url, json={"entry_date": "2026-05-01"}, headers=auth(f.owner))
    r = await client.get(url, headers=auth(f.owner))
    talk = {e["id"]: e["talk"] for e in r.json()}
    assert talk.pop(str(f.entry.id)) == {"reactions": 1, "comments": 2}
    assert talk.pop(str(quiet.id)) == {"reactions": 0, "comments": 0}
    assert list(talk.values()) == [None]  # a draft


async def test_query_counts_do_not_grow(client, db_session):
    """More diaries, entries, comments and people cost no more queries."""
    reader = await make_user(db_session, display_name="Reader", subscription_tier="family")

    async def add_diaries(n: int) -> str:
        for i in range(n):
            other = await make_user(db_session, display_name=f"P{i}", subscription_tier="family")
            theirs = await make_diary(db_session, other, name=f"Theirs {other.id}")
            mine = await make_diary(db_session, reader, name=f"Mine {other.id}")
            mine.owned_since = ago(days=9)
            await db_session.commit()
            await share(db_session, theirs, reader, role="editor")
            await share(db_session, mine, other)
            for diary in (theirs, mine):
                entry = await published(db_session, diary)
                await comment(db_session, entry, reader, at=ago(hours=1))
                await comment(db_session, entry, other)
                await react(db_session, entry, other)
                # Row 128: a draft the reader may look at in each, theirs as an editor.
                draft = await make_entry(db_session, diary)
                draft.created_by_user_id = other.id
                await db_session.commit()
        return str(mine.id)

    async def queries(url: str) -> int:
        n = 0

        def count(*_):
            nonlocal n
            n += 1

        from app.core.database import get_engine

        engine = get_engine().sync_engine
        event.listen(engine, "before_cursor_execute", count)
        try:
            assert (await client.get(url, headers=auth(reader))).status_code == 200
        finally:
            event.remove(engine, "before_cursor_execute", count)
        return n

    async def all_of(diary_id: str) -> list[int]:
        urls = ("feed", "feed/summary", "bell", "diaries", f"diaries/{diary_id}/entries")
        return [await queries(f"/v1/{u}") for u in urls]

    diary_id = await add_diaries(1)
    few = await all_of(diary_id)
    await add_diaries(3)
    assert await all_of(diary_id) == few
    kinds = [n["kind"] for n in await _bell(client, reader)]
    assert kinds.count("drafts") == 8  # both sides of all four
    assert min(few) > 0
