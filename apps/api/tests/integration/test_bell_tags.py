"""Row 148: what the bell says to someone tagged in an entry."""

from __future__ import annotations

import pytest

from tests.integration.talk_helpers import ago, auth, comment, make_family, react
from tests.integration.test_bell import _bell, _new
from tests.integration.test_feed_tags import tag


@pytest.fixture
async def f(client, db_session):
    return await make_family(db_session)


async def test_who_tagged_you_and_where(client, db_session, f):
    await tag(db_session, f.entry, f.eve, f.owner)
    (line,) = await _bell(client, f.eve)
    assert (line["kind"], line["names"]) == ("tagged", ["Sam"])
    assert (line["entry_id"], line["entry_title"]) == (str(f.entry.id), f.entry.title)
    assert (line["diary_id"], line["diary_name"], line["is_new"]) == (None, None, True)
    assert await _new(client, f.eve) == 1


async def test_someone_in_the_diary_hears_too_and_reads_which(client, db_session, f):
    await tag(db_session, f.entry, f.mary, f.owner)
    (line,) = await _bell(client, f.mary)
    assert (line["kind"], line["diary_name"]) == ("tagged", f.diary.name)


@pytest.mark.parametrize("status", ["draft", "just_us"])
async def test_nothing_until_it_is_for_everyone(client, db_session, f, status):
    f.entry.status = status
    await tag(db_session, f.entry, f.eve, f.owner, at=ago(days=40))
    assert (await _bell(client, f.eve), await _new(client, f.eve)) == ([], 0)
    f.entry.status, f.entry.published_at = "published", ago(minutes=5)
    await db_session.commit()
    (line,) = await _bell(client, f.eve)
    assert line["is_new"] is True


async def test_seen_and_then_gone_after_a_month(client, db_session, f):
    f.entry.published_at = ago(days=50)
    await tag(db_session, f.entry, f.eve, f.owner, at=ago(days=2))
    r = await client.post(
        "/v1/bell/seen", json={"up_to": ago(days=1).isoformat()}, headers=auth(f.eve)
    )
    assert r.status_code == 204
    (line,) = await _bell(client, f.eve)
    assert (line["is_new"], await _new(client, f.eve)) == (False, 0)
    await tag(db_session, f.entry, f.ana, f.owner, at=ago(days=31))
    assert await _bell(client, f.ana) == []


async def test_later_comments_on_an_entry_you_commented_on(client, db_session, f):
    """Like someone in the diary: only after commenting, and not about reactions."""
    f.entry.published_at = ago(days=6)
    await tag(db_session, f.entry, f.eve, f.owner, at=ago(days=5))
    await comment(db_session, f.entry, f.mary, at=ago(hours=5))
    await react(db_session, f.entry, f.ana)
    assert [n["kind"] for n in await _bell(client, f.eve)] == ["tagged"]
    await comment(db_session, f.entry, f.eve, at=ago(hours=4))
    await comment(db_session, f.entry, f.mary, at=ago(hours=3))
    lines = await _bell(client, f.eve)
    assert [n["kind"] for n in lines] == ["also_commented", "tagged"]
    assert (lines[0]["diary_id"], lines[0]["diary_name"]) == (None, None)
    assert await _new(client, f.eve) == 2
    # The owner hears what Eve said, by name.
    assert ["Eve"] in [n["names"] for n in await _bell(client, f.owner)]


async def test_untagged_the_lines_are_gone(client, db_session, f):
    await tag(db_session, f.entry, f.eve, f.owner, at=ago(days=5))
    await comment(db_session, f.entry, f.eve, at=ago(hours=4))
    await comment(db_session, f.entry, f.mary, at=ago(hours=3))
    r = await client.post(
        f"/v1/entries/{f.entry.id}/tags/remove",
        json={"user_id": str(f.eve.id)},
        headers=auth(f.eve),
    )
    assert r.status_code == 204
    assert (await _bell(client, f.eve), await _new(client, f.eve)) == ([], 0)
