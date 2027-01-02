"""Row 169: what the owner and editors are told about a draft that shares itself, and that
nobody else can tell."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.models import EntrySelfShare
from app.services.self_share import look_at, with_sharing
from app.workers.utils import db_session as worker_session
from tests.fixtures.factories import make_user
from tests.integration.self_share_helpers import add_photo, make_zoo, ready_draft
from tests.integration.talk_helpers import auth, share

DAY = timedelta(hours=24)


@pytest.fixture
async def zoo(client, db_session):
    return await make_zoo(db_session)


async def _look(entry, now: datetime) -> str | None:
    async with worker_session() as db:
        return await look_at(db, entry.id, now)


async def _get(client, path: str, who):
    r = await client.get(f"/v1{path}", headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()


async def _bell(client, who) -> list[dict]:
    lines = (await _get(client, "/bell", who))["notices"]
    return [n for n in lines if n["kind"] in ("self_share", "self_shared")]


async def _badge(client, who) -> int:
    return (await _get(client, "/feed/summary", who))["new_notices"]


# --- on the entry -----------------------------------------------------------------------


@pytest.mark.parametrize("who", ["sam", "ed"])
async def test_every_page_of_a_draft_says_when(client, zoo, who):
    now = datetime.now(UTC)
    await _look(zoo.entry, now)
    me, did = getattr(zoo, who), zoo.diary.id
    one = await _get(client, f"/entries/{zoo.entry.id}", me)
    listed = (await _get(client, f"/diaries/{did}/entries?status=draft", me))[0]
    review = (await _get(client, f"/diaries/{did}/drafts", me))["entries"][0]
    for shown in (one, listed, review):
        got = shown["self_share"]
        assert (got["state"], got["reason"], got["people"]) == ("scheduled", None, 2)
        assert datetime.fromisoformat(got["shares_at"]) == now + DAY


async def test_an_entry_that_is_not_a_draft_says_nothing(client, zoo):
    await _look(zoo.entry, datetime.now(UTC) - DAY)
    await _look(zoo.entry, datetime.now(UTC))
    assert (await _get(client, f"/entries/{zoo.entry.id}", zoo.sam))["self_share"] is None
    assert "self_share" not in await _get(client, f"/entries/{zoo.entry.id}", zoo.mary)


# --- everything that is about to go out ---------------------------------------------------


async def test_the_banner_lists_what_goes_out_the_soonest_first(client, db_session, zoo):
    now = datetime.now(UTC)
    later = await ready_draft(db_session, zoo.diary, zoo.rule, zoo.sam, title="Later")
    await ready_draft(db_session, zoo.diary, zoo.rule, None, title="No photo")
    await _look(later, now)
    await _look(zoo.entry, now - timedelta(hours=2))
    # A photo was added this minute: it is told at once, without a time yet.
    await ready_draft(db_session, zoo.diary, zoo.rule, zoo.ed, title="Just now")
    for who in (zoo.sam, zoo.ed):
        got = (await _get(client, "/self-shares", who))["entries"]
        assert [e["title"] for e in got] == ["Zoo with Grandma", "Later", "Just now"]
        assert [e["shares_at"] is None for e in got] == [False, False, True]
        assert {(e["diary_name"], e["people"]) for e in got} == {("Nora's Diary", 2)}


async def test_a_viewer_is_told_nothing(client, zoo):
    await _look(zoo.entry, datetime.now(UTC))
    assert await _get(client, "/self-shares", zoo.mary) == {"entries": []}
    assert await _bell(client, zoo.mary) == []
    assert await _badge(client, zoo.mary) == 0


async def test_kept_or_gone_it_leaves_the_banner_and_the_bell(client, db_session, zoo):
    await _look(zoo.entry, datetime.now(UTC))
    r = await client.post(f"/v1/entries/{zoo.entry.id}/self-share/stop", headers=auth(zoo.sam))
    assert r.status_code == 200
    assert (await _get(client, "/self-shares", zoo.ed))["entries"] == []
    assert await _bell(client, zoo.ed) == []


# --- the bell -----------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["sam", "ed"])
async def test_the_bell_says_it_will_be_shared_and_later_that_it_was(
    client, db_session, zoo, who
):
    me, now = getattr(zoo, who), datetime.now(UTC)
    await _look(zoo.entry, now - DAY)
    (line,) = await _bell(client, me)
    assert (line["kind"], line["entry_title"], line["people"], line["is_new"]) == (
        "self_share",
        "Zoo with Grandma",
        2,
        True,
    )
    assert datetime.fromisoformat(line["shares_at"]) == now
    assert await _badge(client, me) == 1
    await share(db_session, zoo.diary, await make_user(db_session))
    await _look(zoo.entry, now)
    (line,) = await _bell(client, me)
    assert (line["kind"], line["people"], line["shares_at"]) == ("self_shared", 3, None)
    assert await _badge(client, me) == 1


async def test_a_change_moves_the_time_but_is_not_news_again(client, db_session, zoo):
    first = datetime.now(UTC) - timedelta(hours=5)
    await _look(zoo.entry, first)
    await client.post(
        "/v1/bell/seen", headers=auth(zoo.sam), json={"up_to": datetime.now(UTC).isoformat()}
    )
    await add_photo(db_session, zoo.entry, zoo.ed)
    again = datetime.now(UTC)
    await _look(zoo.entry, again)
    (line,) = await _bell(client, zoo.sam)
    assert line["is_new"] is False
    assert datetime.fromisoformat(line["shares_at"]) == again + DAY
    assert await _badge(client, zoo.sam) == 0


async def test_who_wants_no_notices_about_diaries_gets_none(client, db_session, zoo):
    await _look(zoo.entry, datetime.now(UTC))
    zoo.sam.notify_diary = False
    await db_session.commit()
    assert await _bell(client, zoo.sam) == []
    assert await _badge(client, zoo.sam) == 0


@pytest.mark.parametrize("after", ["unpublish", "trash"])
async def test_taken_back_the_bell_no_longer_says_it_was_shared(client, db_session, zoo, after):
    await _look(zoo.entry, datetime.now(UTC) - DAY)
    await _look(zoo.entry, datetime.now(UTC))
    assert len(await _bell(client, zoo.sam)) == 1
    url = f"/v1/entries/{zoo.entry.id}"
    if after == "trash":
        await client.delete(url, headers=auth(zoo.sam))
    else:
        await client.post(f"{url}/unpublish", headers=auth(zoo.sam))
    assert await _bell(client, zoo.sam) == []


# --- "Keep as draft" as the rule's setting --------------------------------------------------


async def _new_drafts(client, zoo) -> tuple[int, list[str]]:
    status = await _get(client, f"/diaries/{zoo.diary.id}/entries/ai-status", zoo.ed)
    lines = (await _get(client, "/bell", zoo.ed))["notices"]
    return status["new_drafts"], [n["kind"] for n in lines]


async def test_drafts_a_rule_keeps_are_no_news(client, db_session, zoo):
    zoo.entry.created_by_user_id = zoo.sam.id  # so that it is new for Ed
    await db_session.commit()
    assert await _new_drafts(client, zoo) == (1, ["drafts"])
    zoo.rule.options = with_sharing({}, "draft", datetime.now(UTC))
    await db_session.commit()
    assert await _new_drafts(client, zoo) == (0, [])
    # It is still there to read, and a rule that is off counts as "ask".
    assert len(await _get(client, f"/diaries/{zoo.diary.id}/entries?status=draft", zoo.ed)) == 1
    zoo.rule.enabled = False
    await db_session.commit()
    assert (await _new_drafts(client, zoo))[0] == 1


async def test_the_clock_goes_with_its_entry(db_session, zoo):
    await _look(zoo.entry, datetime.now(UTC))
    await db_session.delete(zoo.entry)
    await db_session.commit()
    assert await db_session.get(EntrySelfShare, zoo.entry.id, populate_existing=True) is None
