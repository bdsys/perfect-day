"""Just for us: publishing for the owner and editors only, and changing your mind.

That everyone else sees no trace of it is in test_just_us_leaves_no_trace.py.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.models import Entry, EntryComment, EntryReaction, User
from app.services.email.roundup import lines_for
from app.services.photo_shares import ensure_photo_share_allowed
from tests.fixtures.factories import make_entry, make_entry_photo, make_photo, make_user
from tests.integration.photo_helpers import jpeg_with_exif, upload_photo
from tests.integration.talk_helpers import ago, auth, comment, make_family, react, share


@pytest.fixture
async def f(client, db_session):
    """Sam owns Nora's Diary, Uma edits it, Mary and Ana view it."""
    f = await make_family(db_session)
    f.uma = await make_user(db_session, display_name="Uma")
    await share(db_session, f.diary, f.uma, role="editor")
    return f


async def _publish(client, who: User, entry: Entry, audience: str | None = None):
    body = {"audience": audience} if audience else None
    return await client.post(f"/v1/entries/{entry.id}/publish", json=body, headers=auth(who))


async def _audience(client, who: User, entry: Entry, audience: str):
    return await client.put(
        f"/v1/entries/{entry.id}/audience", json={"audience": audience}, headers=auth(who)
    )


async def _status(client, who: User, entry: Entry) -> int:
    return (await client.get(f"/v1/entries/{entry.id}", headers=auth(who))).status_code


async def _feed(client, who: User) -> dict:
    r = await client.get("/v1/feed", headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()


async def _summary(client, who: User) -> dict:
    return (await client.get("/v1/feed/summary", headers=auth(who))).json()


def _message(r) -> str:
    return r.json()["error"]["message"]


# --- Publishing ---------------------------------------------------------------------------


async def test_publish_is_for_everyone_unless_told_otherwise(client, db_session, f):
    for audience in (None, "everyone"):
        draft = await make_entry(db_session, f.diary)
        r = await _publish(client, f.owner, draft, audience)
        assert (r.status_code, r.json()["status"]) == (200, "published"), r.text
        assert await _status(client, f.mary, draft) == 200


async def test_publish_just_for_us(client, db_session, f):
    draft = await make_entry(db_session, f.diary, title="A hard day")
    r = await _publish(client, f.owner, draft, "us")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "just_us"
    assert r.json()["published_at"] is not None
    assert await _status(client, f.uma, draft) == 200
    assert await _status(client, f.mary, draft) == 404


async def test_publish_just_for_us_only_what_was_read(client, db_session, f):
    """The version on screen and who it is for travel together (the review page)."""
    draft = await make_entry(db_session, f.diary, title="A hard day")
    one = (await client.get(f"/v1/entries/{draft.id}", headers=auth(f.owner))).json()
    url = f"/v1/entries/{draft.id}/publish"

    old = await client.post(url, json={"audience": "us", "version": "old"}, headers=auth(f.owner))
    assert (old.status_code, _message(old)) == (409, "draft_changed")
    assert await _status(client, f.mary, draft) == 404

    body = {"audience": "us", "version": one["review_version"]}
    r = await client.post(url, json=body, headers=auth(f.uma))
    assert (r.status_code, r.json()["status"]) == (200, "just_us"), r.text
    assert await _status(client, f.mary, draft) == 404


async def test_those_who_edit_find_it_by_month_and_by_its_words(client, db_session, f):
    entry = await make_entry(db_session, f.diary, title="A hard day", status="just_us")
    entry.published_at = datetime.now(UTC)
    f.entry.entry_date = entry.entry_date
    await db_session.commit()
    entries = f"/v1/diaries/{f.diary.id}/entries"

    async def found(who: User) -> tuple[set, set]:
        month = await client.get(f"{entries}/month", headers=auth(who))
        search = await client.post(f"{entries}/search", json={"q": "hard"}, headers=auth(who))
        assert (month.status_code, search.status_code) == (200, 200), month.text + search.text
        return (
            {(e["title"], e["status"]) for e in month.json()["entries"]},
            {(e["title"], e["status"]) for e in search.json()["entries"]},
        )

    public, private = ("Swings at Maple Park", "published"), ("A hard day", "just_us")
    for who in (f.owner, f.uma):
        assert await found(who) == ({public, private}, {private})
    f.owner.subscription_tier = "plus"  # no editors: Uma is a viewer now
    await db_session.commit()
    for who in (f.uma, f.mary):
        assert await found(who) == ({public}, set())


async def test_an_editor_may_too_and_a_viewer_may_not(client, db_session, f):
    draft = await make_entry(db_session, f.diary)
    assert (await _publish(client, f.uma, draft, "us")).json()["status"] == "just_us"
    assert (await _audience(client, f.uma, draft, "everyone")).json()["status"] == "published"
    assert (await _audience(client, f.mary, draft, "us")).status_code == 403


async def test_an_unknown_audience_publishes_nothing(client, db_session, f):
    draft = await make_entry(db_session, f.diary)
    assert (await _publish(client, f.owner, draft, "grandparents")).status_code == 422
    await db_session.refresh(draft)
    assert draft.status == "draft"


async def test_a_page_left_open_cannot_show_it_to_everyone(client, db_session, f):
    """The other parent still sees a draft with its Publish button."""
    draft = await make_entry(db_session, f.diary)
    await _publish(client, f.owner, draft, "us")
    r = await _publish(client, f.uma, draft)
    assert (r.status_code, r.json()["status"]) == (200, "just_us")
    assert await _status(client, f.mary, draft) == 404


async def test_it_cannot_go_back_to_a_draft(client, db_session, f):
    """The draft wouldn't remember it was private, and the next Publish is for everyone."""
    draft = await make_entry(db_session, f.diary)
    await _publish(client, f.owner, draft, "us")
    r = await client.post(f"/v1/entries/{draft.id}/unpublish", headers=auth(f.owner))
    assert (r.status_code, _message(r)) == (409, "just_us")


async def test_a_draft_has_no_audience_yet(client, db_session, f):
    draft = await make_entry(db_session, f.diary)
    r = await _audience(client, f.owner, draft, "us")
    assert (r.status_code, _message(r)) == (409, "not_published")


async def test_the_trash_gives_it_back_as_it_was(client, db_session, f):
    draft = await make_entry(db_session, f.diary)
    await _publish(client, f.owner, draft, "us")
    url = f"/v1/entries/{draft.id}"
    assert (await client.delete(url, headers=auth(f.owner))).status_code == 204
    r = await client.post(f"{url}/restore", headers=auth(f.owner))
    assert (r.status_code, r.json()["status"]) == (200, "just_us")
    assert await _status(client, f.mary, draft) == 404


async def test_published_lists_it_for_those_who_edit(client, db_session, f):
    draft = await make_entry(db_session, f.diary)
    await _publish(client, f.owner, draft, "us")
    await make_entry(db_session, f.diary)  # still a draft
    await comment(db_session, draft, f.uma)
    url = f"/v1/diaries/{f.diary.id}/entries"
    for who in (f.owner, f.uma):
        r = await client.get(url, params={"status": "published"}, headers=auth(who))
        assert {e["id"]: e["status"] for e in r.json()} == {
            str(draft.id): "just_us",
            str(f.entry.id): "published",
        }
        [private] = [e for e in r.json() if e["status"] == "just_us"]
        assert private["talk"] == {"reactions": 0, "comments": 1}


# --- Changing your mind -------------------------------------------------------------------


async def test_making_it_private_takes_it_away_with_all_that_was_said(client, db_session, f):
    await comment(db_session, f.entry, f.ana, "So high!", at=ago(hours=3))
    await comment(db_session, f.entry, f.mary, "Bless her", at=ago(hours=2))
    await comment(db_session, f.entry, f.owner, "Thank you", at=ago(hours=1))
    await react(db_session, f.entry, f.mary)
    assert (await _summary(client, f.mary))["new_entries"] == 1
    assert (await _summary(client, f.mary))["new_notices"] == 1  # Sam answered

    r = await _audience(client, f.owner, f.entry, "us")
    assert (r.status_code, r.json()["status"]) == (200, "just_us")
    assert (await _feed(client, f.mary))["entries"] == []
    summary = await _summary(client, f.mary)
    assert (summary["new_entries"], summary["new_notices"]) == (0, 0)
    assert (await client.get("/v1/bell", headers=auth(f.mary))).json()["notices"] == []
    # Not even her own words, until it is for everyone again.
    talk = f"/v1/entries/{f.entry.id}/talk"
    assert (await client.get(talk, headers=auth(f.mary))).status_code == 404

    # The parents still have all of it, notices too.
    said = (await client.get(talk, headers=auth(f.owner))).json()
    assert [c["body"] for c in said["comments"]] == ["So high!", "Bless her", "Thank you"]
    assert len(said["reactions"]) == 1
    assert (await _summary(client, f.owner))["new_notices"] == 3


async def test_sharing_it_with_everyone_is_news_and_shows_what_was_said(client, db_session, f):
    await comment(db_session, f.entry, f.mary, "Bless her", at=ago(hours=2))
    f.entry.published_at = ago(days=20)
    await db_session.commit()
    await client.post(
        "/v1/feed/seen", json={"up_to": datetime.now(UTC).isoformat()}, headers=auth(f.mary)
    )
    await _audience(client, f.owner, f.entry, "us")
    r = await client.post(
        f"/v1/entries/{f.entry.id}/comments", json={"body": "Between us"}, headers=auth(f.uma)
    )
    assert r.status_code == 201, r.text
    assert (await _summary(client, f.mary))["new_entries"] == 0

    r = await _audience(client, f.owner, f.entry, "everyone")
    assert (r.status_code, r.json()["status"]) == (200, "published")
    assert datetime.fromisoformat(r.json()["published_at"]) > ago(minutes=5)
    feed = await _feed(client, f.mary)
    assert [e["id"] for e in feed["entries"]] == [str(f.entry.id)]
    assert feed["new_entry_ids"] == [str(f.entry.id)]
    assert feed["entries"][0]["just_us"] is False
    said = (await client.get(f"/v1/entries/{f.entry.id}/talk", headers=auth(f.mary))).json()
    assert [c["body"] for c in said["comments"]] == ["Bless her", "Between us"]


async def test_asking_for_what_it_already_is_changes_nothing(client, db_session, f):
    before = f.entry.published_at
    r = await _audience(client, f.owner, f.entry, "everyone")
    assert datetime.fromisoformat(r.json()["published_at"]) == before  # not news again


# --- An editor's own pages ----------------------------------------------------------------


async def test_an_editor_has_it_in_the_feed_marked(client, db_session, f):
    draft = await make_entry(db_session, f.diary)
    await _publish(client, f.owner, draft, "us")
    feed = await _feed(client, f.uma)
    assert {e["id"]: e["just_us"] for e in feed["entries"]} == {
        str(draft.id): True,
        str(f.entry.id): False,
    }
    assert str(draft.id) in feed["new_entry_ids"]


async def test_an_editor_the_plan_no_longer_allows_loses_it_until_it_does(client, db_session, f):
    """Also one she published herself. Nothing is opened to anyone meanwhile."""
    draft = await make_entry(db_session, f.diary)
    await _publish(client, f.uma, draft, "us")
    for tier, sees in (("plus", False), ("family", True)):
        f.owner.subscription_tier = tier
        await db_session.commit()
        assert await _status(client, f.uma, draft) == (200 if sees else 404)
        in_feed = {e["id"] for e in (await _feed(client, f.uma))["entries"]}
        assert (str(draft.id) in in_feed) is sees
        assert await _status(client, f.mary, draft) == 404
        assert await _status(client, f.owner, draft) == 200


# --- Photos -------------------------------------------------------------------------------


async def test_its_photos_go_with_it_at_their_own_address_too(client, db_session, f):
    photo_id = await upload_photo(client, auth(f.owner), jpeg_with_exif())
    r = await client.post(
        f"/v1/entries/{f.entry.id}/photos", json={"photo_id": photo_id}, headers=auth(f.owner)
    )
    assert r.status_code == 201, r.text

    async def looks(who: User) -> list[int]:
        answers = []
        for kind in ("full", "thumb", "original", "screen"):
            r = await client.get(f"/v1/photos/{photo_id}", params={"kind": kind}, headers=auth(who))
            if r.status_code == 200:  # so the next look asks again
                assert r.headers["cache-control"] == "private, no-store"
            answers.append(r.status_code)
        return answers

    assert await looks(f.mary) == [200] * 4
    await _audience(client, f.owner, f.entry, "us")
    assert await looks(f.mary) == [404] * 4
    assert await looks(f.uma) == [200] * 4
    await _audience(client, f.owner, f.entry, "everyone")
    assert await looks(f.mary) == [200] * 4


async def test_sent_photo_links_stop_while_it_is_private(client, db_session, f):
    photo = await make_photo(db_session, user=f.owner)
    await make_entry_photo(db_session, entry=f.entry, photo=photo)
    await db_session.commit()
    url, body = f"/v1/entries/{f.entry.id}/photo-shares", {"photo_ids": [str(photo.id)]}
    r = await client.post(url, json=body, headers=auth(f.owner))
    assert r.status_code == 201, r.text
    token = r.json()["url_token"]

    async def opens() -> tuple[int, int]:
        page = await client.get(f"/v1/public/{token}")
        claim = await client.post(
            "/v1/photo-shares/claim", json={"token": token}, headers=auth(f.owner)
        )
        return page.status_code, claim.status_code

    assert await opens() == (200, 409)  # 409: your own link
    await _audience(client, f.owner, f.entry, "us")
    assert await opens() == (404, 404)
    r = await client.post(url, json=body, headers=auth(f.owner))
    assert (r.status_code, _message(r)) == (409, "just_us")
    await _audience(client, f.owner, f.entry, "everyone")
    assert await opens() == (200, 409)


async def test_a_link_that_cannot_open_takes_no_place_on_the_plan(client, db_session, f):
    f.owner.subscription_tier = "free"  # three open links
    photo = await make_photo(db_session, user=f.owner)
    await make_entry_photo(db_session, entry=f.entry, photo=photo)
    await db_session.commit()
    url, body = f"/v1/entries/{f.entry.id}/photo-shares", {"photo_ids": [str(photo.id)]}
    for expect in (201, 201, 201, 403):
        assert (await client.post(url, json=body, headers=auth(f.owner))).status_code == expect
    await _audience(client, f.owner, f.entry, "us")
    await ensure_photo_share_allowed(db_session, f.diary, datetime.now(UTC))  # raises if full
    await db_session.rollback()


# --- The Sunday email ---------------------------------------------------------------------


async def test_the_sunday_email_counts_it_for_the_parents_only(client, db_session, f):
    now = datetime.now(UTC) + timedelta(minutes=1)

    async def lines(who: User) -> list[str]:
        return [line.text for line in await lines_for(db_session, who, now)]

    await comment(db_session, f.entry, f.ana)
    assert await lines(f.mary) == ["From Sam: 1 new entry."]
    await _audience(client, f.owner, f.entry, "us")
    assert await lines(f.mary) == []
    assert await lines(f.uma) == ["From Sam: 1 new comment."]
    assert await lines(f.owner) == ["Your diary: 1 new comment."]


async def test_comments_on_an_entry_that_is_a_draft_again_are_not_news(client, db_session, f):
    """Nobody can open them, so the email doesn't count them."""
    await comment(db_session, f.entry, f.ana)
    r = await client.post(f"/v1/entries/{f.entry.id}/unpublish", headers=auth(f.owner))
    assert r.status_code == 200
    lines = await lines_for(db_session, f.owner, datetime.now(UTC) + timedelta(minutes=1))
    assert not any("comment" in line.text for line in lines)


async def test_talking_about_it_works_for_those_who_see_it(client, db_session, f):
    draft = await make_entry(db_session, f.diary)
    await _publish(client, f.owner, draft, "us")
    base = f"/v1/entries/{draft.id}"
    for who, expect in ((f.uma, (200, 201)), (f.mary, (404, 404))):
        r = await client.put(f"{base}/reaction", json={"kind": "love"}, headers=auth(who))
        c = await client.post(f"{base}/comments", json={"body": "Us two"}, headers=auth(who))
        assert (r.status_code, c.status_code) == expect
    for model in (EntryReaction, EntryComment):
        rows = await db_session.execute(
            model.__table__.select().where(model.__table__.c.entry_id == draft.id)
        )
        assert [row.user_id for row in rows] == [f.uma.id]
