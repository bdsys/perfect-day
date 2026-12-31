"""Row 166: answering a comment, one level deep, and reacting to one."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import event, func, select

from app.models import CommentReaction, EntryComment, EntryTag
from tests.fixtures.factories import make_user
from tests.integration.talk_helpers import (
    ago,
    auth,
    comment,
    make_family,
    published,
    react_to,
    share,
)


@pytest.fixture
async def f(db_session):
    return await make_family(db_session)


async def talk(client, f, who, **params) -> dict:
    r = await client.get(f"/v1/entries/{f.entry.id}/talk", params=params, headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()


def url(f, said=None) -> str:
    base = f"/v1/entries/{f.entry.id}/comments"
    return f"{base}/{said.id if hasattr(said, 'id') else said}/reaction" if said else base


async def reply(client, f, who, to, body="She does!"):
    said = {"body": body, "reply_to": str(getattr(to, "id", to))}
    return await client.post(url(f), json=said, headers=auth(who))


async def test_everyone_who_reads_the_entry_replies_and_reacts(client, db_session, f):
    """Owner, viewer, editor and a tagged friend; a stranger is told there is nothing."""
    editor, tagged = await make_user(db_session, display_name="Ed"), f.eve
    await share(db_session, f.diary, editor, "editor")
    stranger = await make_user(db_session, display_name="Zed")
    said = await comment(db_session, f.entry, f.mary, "She looks so happy", at=ago(hours=2))
    db_session.add(EntryTag(entry_id=f.entry.id, user_id=tagged.id, tagged_by_user_id=f.owner.id))
    await db_session.commit()
    for who in (f.owner, f.mary, editor, tagged):
        r = await reply(client, f, who, said, f"Says {who.display_name}")
        assert r.status_code == 201, r.text
        assert r.json()["reply_to"] == str(said.id) and r.json()["reactions"] == []
        r = await client.put(url(f, said), json={"kind": "love"}, headers=auth(who))
        assert r.status_code == 200, r.text
    assert (await reply(client, f, stranger, said)).status_code == 404
    for call in (client.put(url(f, said), json={"kind": "love"}, headers=auth(stranger)),
                 client.delete(url(f, said), headers=auth(stranger))):  # fmt: skip
        assert (await call).status_code == 404

    shown = (await talk(client, f, tagged))["comments"]
    assert [c["body"] for c in shown] == [
        "She looks so happy", "Says Sam", "Says Mary", "Says Ed", "Says Eve",
    ]  # fmt: skip
    assert [c["reply_to"] for c in shown] == [None, *[str(said.id)] * 4]
    assert shown[0]["reactions"] == [
        {"kind": "love", "name": name, "mine": name == "Eve"}
        for name in ("Sam", "Mary", "Ed", "Eve")
    ]


async def test_replies_stand_under_their_comment(client, db_session, f):
    first = await comment(db_session, f.entry, f.mary, "first", at=ago(hours=5))
    await comment(db_session, f.entry, f.ana, "second", at=ago(hours=4))
    await comment(db_session, f.entry, f.owner, "to first", at=ago(hours=1), to=first)
    await comment(db_session, f.entry, f.ana, "to first, earlier", at=ago(hours=3), to=first)
    shown = await talk(client, f, f.mary)
    assert [c["body"] for c in shown["comments"]] == [
        "first", "to first, earlier", "to first", "second",
    ]  # fmt: skip


async def test_one_level_and_only_on_the_same_entry(client, db_session, f):
    said = await comment(db_session, f.entry, f.mary)
    under = await comment(db_session, f.entry, f.ana, to=said)
    r = await reply(client, f, f.owner, under)
    assert (r.status_code, r.json()["error"]["message"]) == (422, "reply_to_a_reply")
    other = await comment(db_session, await published(db_session, f.diary), f.mary)
    for gone in (other, uuid.uuid4()):
        r = await reply(client, f, f.owner, gone)
        assert (r.status_code, r.json()["error"]["message"]) == (409, "comment_deleted")
        r = await client.put(url(f, gone), json={"kind": "like"}, headers=auth(f.owner))
        assert r.status_code == 404
    assert await db_session.scalar(select(func.count()).select_from(EntryComment)) == 3


async def test_a_reply_while_its_comment_is_being_deleted(client, db_session, f):
    """Whichever comes first: never an error, and nothing left without its comment."""
    for _ in range(5):
        said = await comment(db_session, f.entry, f.mary)
        sent, deleted = await asyncio.gather(
            reply(client, f, f.ana, said),
            client.delete(f"{url(f)}/{said.id}", headers=auth(f.mary)),
        )
        assert deleted.status_code == 204
        assert sent.status_code in (201, 409), sent.text
        assert await db_session.scalar(select(func.count()).select_from(EntryComment)) == 0


async def test_one_reaction_each_changed_and_taken_back(client, db_session, f):
    said = await comment(db_session, f.entry, f.mary)
    await react_to(db_session, said, f.owner, "laugh", at=ago(hours=1))
    before = await db_session.scalar(select(CommentReaction.reacted_at))
    r = await client.put(url(f, said), json={"kind": "yay"}, headers=auth(f.owner))
    assert r.json() == [{"kind": "yay", "name": "Sam", "mine": True}]
    assert await db_session.scalar(select(CommentReaction.reacted_at)) == before  # not news again
    for _ in range(2):
        r = await client.delete(url(f, said), headers=auth(f.owner))
        assert (r.status_code, r.json()) == (200, [])
    r = await client.put(url(f, said), json={"kind": "angry"}, headers=auth(f.owner))
    assert r.status_code == 422


async def test_a_name_is_needed_first(client, db_session, f):
    said = await comment(db_session, f.entry, f.mary)
    f.ana.display_name = None
    await db_session.commit()
    r = await client.put(url(f, said), json={"kind": "love"}, headers=auth(f.ana))
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "display_name_required")
    assert (await reply(client, f, f.ana, said)).status_code == 409


async def test_who_deletes_a_reply(client, db_session, f):
    said = await comment(db_session, f.entry, f.mary)
    under = await comment(db_session, f.entry, f.ana, to=said)
    can = {c["id"]: c["can_delete"] for c in (await talk(client, f, f.mary))["comments"]}
    assert can == {str(said.id): True, str(under.id): False}
    where = f"{url(f)}/{under.id}"
    assert (await client.delete(where, headers=auth(f.mary))).status_code == 403
    assert (await client.delete(where, headers=auth(f.owner))).status_code == 204
    assert [c["id"] for c in (await talk(client, f, f.mary))["comments"]] == [str(said.id)]


async def test_pages_go_by_the_last_thing_said_without_gaps(client, db_session, f):
    """A new reply or reaction brings an old comment to the first page, shown in the order
    written, so a notice finds it and "seen" can't pass over it."""
    said = [
        await comment(db_session, f.entry, f.mary, f"n{i}", at=ago(hours=200 - i))
        for i in range(60)
    ]
    await comment(db_session, f.entry, f.ana, "late", at=ago(minutes=9), to=said[0])
    await react_to(db_session, said[1], f.ana, at=ago(minutes=5))
    await react_to(db_session, said[3], f.owner, at=ago(minutes=4))
    first = await talk(client, f, f.owner)
    tops = [c["body"] for c in first["comments"] if not c["reply_to"]]
    assert tops == ["n0", "n1", "n3", *(f"n{i}" for i in range(13, 60))]
    assert first["comments"][1]["body"] == "late" and first["has_earlier"]

    # The last of that page is answered, or deleted, while they read: neither a repeat nor a gap.
    await comment(db_session, f.entry, f.ana, "just now", to=said[13])
    await db_session.delete(said[13])
    await db_session.commit()
    rest = await talk(client, f, f.owner, before=first["earlier"])
    assert [c["body"] for c in rest["comments"]] == ["n2", *(f"n{i}" for i in range(4, 13))]
    assert (rest["has_earlier"], rest["earlier"]) == (False, None)


@pytest.mark.parametrize(
    "wrong", ["", "x", "2026-12-30~", "2026-12-30T10:00:00~00000000-0000-4000-8000-000000000000"]
)
async def test_a_wrong_place_to_go_on_from(client, f, wrong):
    """A page from before the release sends a comment's id; it then starts over by itself."""
    for before in (wrong, str(uuid.uuid4())):
        r = await client.get(
            f"/v1/entries/{f.entry.id}/talk", params={"before": before}, headers=auth(f.mary)
        )
        assert r.status_code == 400 and "invalid_cursor" in r.text


async def test_whoever_reacted_to_a_comment_can_be_mentioned(client, db_session, f):
    """Their name is on the entry already."""
    said = await comment(db_session, f.entry, f.mary)
    await react_to(db_session, said, f.ana)
    r = await client.get(f"/v1/entries/{f.entry.id}/mentionable", headers=auth(f.mary))
    assert [p["name"] for p in r.json()] == ["Ana", "Sam"]


async def test_query_counts_do_not_grow(client, db_session, db_engine, f):
    from app.core import database

    said = await comment(db_session, f.entry, f.mary)
    await talk(client, f, f.mary)
    counted: list[str] = []
    engine = database.get_engine().sync_engine

    @event.listens_for(engine, "before_cursor_execute")
    def count(conn, cursor, statement, *_):
        counted.append(statement)

    async def queries() -> int:
        counted.clear()
        await talk(client, f, f.mary)
        return len(counted)

    try:
        few = await queries()
        for _ in range(8):
            more = await comment(db_session, f.entry, f.ana)
            for to in (said, more):
                await react_to(db_session, await comment(db_session, f.entry, f.ana, to=to), f.mary)
        assert few > 0 and await queries() == few
    finally:
        event.remove(engine, "before_cursor_execute", count)
