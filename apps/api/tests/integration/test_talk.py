"""Row 122: reacting to an entry and commenting on it: who can, who sees, who deletes."""

from __future__ import annotations

import uuid
from datetime import timedelta
from types import MethodType

import pytest
from sqlalchemy import delete, func, select

from app.models import DiaryPermission, EntryComment, EntryReaction
from tests.fixtures.factories import make_diary, make_entry, make_user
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


def _talk(entry) -> str:
    return f"/v1/entries/{entry.id}/talk"


def _comments(entry) -> str:
    return f"/v1/entries/{entry.id}/comments"


def _reaction(entry) -> str:
    return f"/v1/entries/{entry.id}/reaction"


async def _count(db, model) -> int:
    return await db.scalar(select(func.count()).select_from(model))


async def test_a_viewer_reacts_and_comments_and_everyone_sees_who(client, f):
    r = await client.put(_reaction(f.entry), json={"kind": "love"}, headers=auth(f.mary))
    assert r.status_code == 200
    assert r.json() == [{"kind": "love", "name": "Mary", "mine": True}]
    r = await client.post(_comments(f.entry), json={"body": " So high! "}, headers=auth(f.mary))
    assert r.status_code == 201
    written = r.json()
    assert written["body"] == "So high!"
    assert written["author"] == {
        "id": str(f.mary.id),
        "name": "Mary",
        "avatar": {"kind": "initial"},
    }
    assert written["can_delete"] is True

    for who, can_delete in ((f.ana, False), (f.owner, True), (f.mary, True)):
        r = await client.get(_talk(f.entry), headers=auth(who))
        assert r.status_code == 200
        assert r.json() == {
            "diary_name": "Nora's Diary",
            "reactions": [{"kind": "love", "name": "Mary", "mine": who is f.mary}],
            "comments": [{**written, "can_delete": can_delete}],
            "has_earlier": False,
            "earlier": None,
            "gif_key": None,
            "guests": [],
            "can_tag": who is f.owner,
            "as_of": written["created_at"] if who is f.owner else None,
        }


async def test_the_owner_can_react_and_comment_too(client, f):
    r = await client.put(_reaction(f.entry), json={"kind": "yay"}, headers=auth(f.owner))
    assert r.status_code == 200
    r = await client.post(_comments(f.entry), json={"body": "Thanks!"}, headers=auth(f.owner))
    assert r.status_code == 201


async def _every_call(client, entry, written, headers) -> list[int]:
    return [
        (await client.get(_talk(entry), headers=headers)).status_code,
        (await client.put(_reaction(entry), json={"kind": "like"}, headers=headers)).status_code,
        (await client.delete(_reaction(entry), headers=headers)).status_code,
        (await client.post(_comments(entry), json={"body": "Hi"}, headers=headers)).status_code,
        (await client.delete(f"{_comments(entry)}/{written.id}", headers=headers)).status_code,
    ]


async def test_outsiders_and_removed_members_get_404(client, db_session, f):
    written = await comment(db_session, f.entry, f.mary)
    assert await _every_call(client, f.entry, written, auth(f.eve)) == [404] * 5
    assert await _every_call(client, f.entry, written, {}) == [401] * 5

    await db_session.execute(delete(DiaryPermission).where(DiaryPermission.user_id == f.mary.id))
    await db_session.commit()
    assert await _every_call(client, f.entry, written, auth(f.mary)) == [404] * 5
    # What they said stays.
    r = await client.get(_talk(f.entry), headers=auth(f.ana))
    assert [c["author"]["name"] for c in r.json()["comments"]] == ["Mary"]
    assert await _count(db_session, EntryReaction) == 0


async def test_a_draft_has_no_talk_and_it_comes_back(client, db_session, f):
    written = await comment(db_session, f.entry, f.mary)
    url = f"/v1/entries/{f.entry.id}"
    assert (await client.post(f"{url}/unpublish", headers=auth(f.owner))).status_code == 200
    for who in (f.owner, f.mary):
        assert await _every_call(client, f.entry, written, auth(who)) == [404] * 5

    assert (await client.post(f"{url}/publish", headers=auth(f.owner))).status_code == 200
    r = await client.get(_talk(f.entry), headers=auth(f.mary))
    assert [c["id"] for c in r.json()["comments"]] == [str(written.id)]


async def test_an_entry_in_the_trash_has_no_talk(client, db_session, f):
    written = await comment(db_session, f.entry, f.mary)
    r = await client.delete(f"/v1/entries/{f.entry.id}", headers=auth(f.owner))
    assert r.status_code in (200, 204)
    assert await _every_call(client, f.entry, written, auth(f.owner)) == [404] * 5


async def test_one_reaction_each_and_changing_keeps_its_time(client, db_session, f):
    first = ago(hours=3)
    await react(db_session, f.entry, f.mary, "love", at=first)
    for kind in ("laugh", "cry", "laugh"):
        r = await client.put(_reaction(f.entry), json={"kind": kind}, headers=auth(f.mary))
        assert r.json() == [{"kind": kind, "name": "Mary", "mine": True}]
    rows = (await db_session.execute(select(EntryReaction.kind, EntryReaction.reacted_at))).all()
    assert [tuple(r) for r in rows] == [("laugh", first)]


async def test_taking_a_reaction_back_twice_is_fine(client, db_session, f):
    await react(db_session, f.entry, f.mary)
    await react(db_session, f.entry, f.ana, "laugh")
    for _ in range(2):
        r = await client.delete(_reaction(f.entry), headers=auth(f.mary))
        assert r.status_code == 200
        assert r.json() == [{"kind": "laugh", "name": "Ana", "mine": False}]


@pytest.mark.parametrize("kind", ["angry", "", None, "Love"])
async def test_unknown_reaction_is_422(client, f, kind):
    r = await client.put(_reaction(f.entry), json={"kind": kind}, headers=auth(f.mary))
    assert r.status_code == 422


@pytest.mark.parametrize("body", ["", "   \n ", "x" * 2001, "\x00", None])
async def test_blank_and_too_long_comments_are_422(client, db_session, f, body):
    r = await client.post(_comments(f.entry), json={"body": body}, headers=auth(f.mary))
    assert r.status_code == 422
    assert await _count(db_session, EntryComment) == 0


@pytest.mark.parametrize(
    ("sent", "kept"),
    [
        ("x" * 2000, "x" * 2000),
        (f"  {'x' * 2000}  ", "x" * 2000),
        ("a\x00b", "ab"),  # Postgres refuses the null character
        ("Line one\n\nLine two", "Line one\n\nLine two"),
        ("<b>hi</b> & 👨‍👩‍👧", "<b>hi</b> & 👨‍👩‍👧"),
    ],
)
async def test_comments_are_kept_as_plain_text(client, f, sent, kept):
    r = await client.post(_comments(f.entry), json={"body": sent}, headers=auth(f.mary))
    assert r.status_code == 201
    assert r.json()["body"] == kept


async def test_who_can_delete_a_comment(client, db_session, f):
    editor = await make_user(db_session, display_name="Ed")
    await share(db_session, f.diary, editor, role="editor")
    first = await comment(db_session, f.entry, f.mary)
    second = await comment(db_session, f.entry, f.mary)
    for who in (f.ana, editor):
        r = await client.delete(f"{_comments(f.entry)}/{first.id}", headers=auth(who))
        assert r.status_code == 403
    assert await _count(db_session, EntryComment) == 2

    r = await client.delete(f"{_comments(f.entry)}/{first.id}", headers=auth(f.mary))
    assert r.status_code == 204
    r = await client.delete(f"{_comments(f.entry)}/{second.id}", headers=auth(f.owner))
    assert r.status_code == 204
    r = await client.delete(f"{_comments(f.entry)}/{second.id}", headers=auth(f.owner))
    assert r.status_code == 404
    assert await _count(db_session, EntryComment) == 0


async def test_a_comment_of_another_entry_is_404(client, db_session, f):
    other = await published(db_session, f.diary, title="Library")
    written = await comment(db_session, other, f.mary)
    r = await client.delete(f"{_comments(f.entry)}/{written.id}", headers=auth(f.mary))
    assert r.status_code == 404
    assert await _count(db_session, EntryComment) == 1


async def test_it_works_on_a_read_only_diary(client, db_session):
    owner = await make_user(db_session, display_name="Sam")  # Free: one diary is writable
    member = await make_user(db_session, display_name="Mary")
    await make_diary(db_session, owner, name="First")
    second = await make_diary(db_session, owner, name="Second")
    await share(db_session, second, member)
    entry = await published(db_session, second)
    r = await client.post(
        f"/v1/diaries/{second.id}/entries",
        json={"entry_date": "2026-05-01"},
        headers=auth(owner),
    )
    assert r.status_code == 403  # read-only

    r = await client.post(_comments(entry), json={"body": "Hi"}, headers=auth(member))
    assert r.status_code == 201
    r = await client.put(_reaction(entry), json={"kind": "like"}, headers=auth(member))
    assert r.status_code == 200


@pytest.mark.parametrize("name", [None, "  "])
async def test_a_name_is_needed_first(client, db_session, f, name):
    f.mary.display_name = name
    await db_session.commit()
    headers = auth(f.mary)
    for r in (
        await client.put(_reaction(f.entry), json={"kind": "love"}, headers=headers),
        await client.post(_comments(f.entry), json={"body": "Hi"}, headers=headers),
    ):
        assert r.status_code == 409
        assert r.json()["detail"]["code"] == "display_name_required"
    assert await _count(db_session, EntryComment) == await _count(db_session, EntryReaction) == 0

    r = await client.patch("/v1/auth/me", json={"display_name": "Grandma"}, headers=headers)
    assert r.status_code == 200
    r = await client.post(_comments(f.entry), json={"body": "Hi"}, headers=headers)
    assert (r.status_code, r.json()["author"]["name"]) == (201, "Grandma")


async def test_a_missing_name_is_someone_never_an_email(client, db_session, f):
    nameless = await make_user(db_session, display_name=None)
    await share(db_session, f.diary, nameless)
    await react(db_session, f.entry, nameless)
    await comment(db_session, f.entry, nameless)
    for who in (f.mary, f.owner, nameless):
        r = await client.get(_talk(f.entry), headers=auth(who))
        assert r.json()["reactions"][0]["name"] == "Someone"
        assert r.json()["comments"][0]["author"]["name"] == "Someone"
        assert "@" not in r.text


async def test_comments_page_back_without_repeats_or_gaps(client, db_session, f):
    start = ago(days=2)
    written = []
    for i in range(120):  # in threes at the same moment
        at = start + timedelta(minutes=i // 3)
        row = EntryComment(entry_id=f.entry.id, user_id=f.mary.id, body=f"c{i}", created_at=at)
        db_session.add(row)
        written.append(row)
    await db_session.commit()
    order = [str(c.id) for c in sorted(written, key=lambda c: (c.created_at, c.id))]

    seen: list[str] = []
    before, pages = None, []
    while True:
        params = {"before": before} if before else {}
        r = await client.get(_talk(f.entry), params=params, headers=auth(f.ana))
        ids = [c["id"] for c in r.json()["comments"]]
        pages.append(len(ids))
        seen = ids + seen
        if not r.json()["has_earlier"]:
            break
        before = r.json()["earlier"]
    assert pages == [50, 50, 20]
    assert seen == order

    # A page left open since before row 166 sends the id of the oldest comment it shows.
    r = await client.get(_talk(f.entry), params={"before": order[-50]}, headers=auth(f.ana))
    assert [c["id"] for c in r.json()["comments"]] == order[-100:-50]
    r = await client.get(_talk(f.entry), params={"before": str(uuid.uuid4())}, headers=auth(f.ana))
    assert r.status_code == 400
    assert "invalid_cursor" in r.text


async def test_the_comment_limit_counts_across_entries(client, db_session, f, monkeypatch):
    from app.middleware.rate_limit import limiter

    other = await published(db_session, f.diary, title="Library")
    # The client fixture turns the limits off; this puts the real check back.
    real = MethodType(type(limiter)._check_request_limit, limiter)
    monkeypatch.setattr(limiter, "_check_request_limit", real)
    limiter.reset()
    try:
        for i in range(10):
            entry = (f.entry, other)[i % 2]
            r = await client.post(_comments(entry), json={"body": "Hi"}, headers=auth(f.mary))
            assert r.status_code == 201
        r = await client.post(_comments(other), json={"body": "Hi"}, headers=auth(f.mary))
        assert r.status_code == 429
        r = await client.post(_comments(other), json={"body": "Hi"}, headers=auth(f.ana))
        assert r.status_code == 201
    finally:
        limiter.reset()


async def test_editors_cannot_reach_talk_on_a_draft(client, db_session, f):
    editor = await make_user(db_session, display_name="Ed")
    await share(db_session, f.diary, editor, role="editor")
    draft = await make_entry(db_session, f.diary)
    assert (await client.get(_talk(draft), headers=auth(editor))).status_code == 404
