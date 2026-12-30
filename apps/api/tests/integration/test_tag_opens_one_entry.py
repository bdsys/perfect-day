"""A tag opens one entry, and nothing else (row 148).

Someone outside the diary asks the API everything it can be asked, before and after they are
tagged (test_just_us_leaves_no_trace.py has the questions). What may change is listed here
exactly: an endpoint that starts answering a tagged person fails until it is added on purpose.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import update

from app.models import Diary, Entry, EntryTag, User
from tests.fixtures.factories import make_entry_photo, make_user
from tests.integration.photo_helpers import jpeg_with_exif, upload_photo
from tests.integration.talk_helpers import auth, comment, published
from tests.integration.test_just_us_leaves_no_trace import (
    BODIES,
    HIDDEN,
    PATH_IDS,
    _add_entry,
    _changed,
    _everything,
    _routes,
    f,  # noqa: F401 - a fixture
)

pytestmark = pytest.mark.asyncio

OPENED = {
    "/v1/entries/{entry_id} {}",
    "/v1/entries/{entry_id}/talk {}",
    "/v1/entries/{entry_id}/mentionable {}",  # names they see there already: test_mentions.py
    "/v1/photos/{photo_id} {}",
    "/v1/photos/{photo_id} {'kind': 'original'}",
    "/v1/photos/{photo_id} {'kind': 'screen'}",
    "/v1/photos/{photo_id} {'kind': 'thumb'}",
    "/v1/photos/{photo_id}/copy {}",
    "/v1/people/{user_id}/avatar {}",  # Uma's, who commented
    "/v1/feed {}",
    "/v1/feed/summary {}",
    "/v1/bell {}",
}


async def _tag(db, f, who, entry_id=HIDDEN) -> None:  # noqa: F811
    db.add(EntryTag(entry_id=entry_id, user_id=who.id, tagged_by_user_id=f.owner.id))
    await db.commit()


async def test_a_tag_opens_the_entry_and_nothing_else(client, db_session, f):  # noqa: F811
    before = await _everything(client, db_session, f, f.eve)
    await _add_entry(db_session, f, "published")
    assert _changed(before, await _everything(client, db_session, f, f.eve)) == {}
    await _tag(db_session, f, f.eve)
    after = await _everything(client, db_session, f, f.eve)
    assert _changed(before, after).keys() == OPENED
    # Nowhere in it: the diary, by name or id, or how old the child was.
    said = str(after)
    assert "Nora's Diary" not in said
    for question in OPENED:
        assert str(f.diary_id) not in str(after[question]), question


@pytest.mark.parametrize("status", ["just_us", "draft"])
@pytest.mark.parametrize("who", ["eve", "mary"])
async def test_a_tag_opens_nothing_before_it_is_for_everyone(
    client, db_session, f, status, who  # noqa: F811
):  # fmt: skip
    person = getattr(f, who)
    before = await _everything(client, db_session, f, person)
    await _add_entry(db_session, f, status)
    await _tag(db_session, f, person)
    assert _changed(before, await _everything(client, db_session, f, person)) == {}


async def _closed(client, db, f, before) -> bool:  # noqa: F811
    return _changed(before, await _everything(client, db, f, f.eve)) == {}


@pytest.mark.parametrize(
    "how",
    ["untagged", "just us", "entry in the trash", "diary in the trash", "owner deletes account"],
)
async def test_it_closes_at_the_next_request(client, db_session, f, how):  # noqa: F811
    before = await _everything(client, db_session, f, f.eve)
    await _add_entry(db_session, f, "published")
    await _tag(db_session, f, f.eve)
    now = datetime.now(UTC)
    if how == "untagged":
        r = await client.post(
            f"/v1/entries/{HIDDEN}/tags/remove",
            json={"user_id": str(f.eve.id)},
            headers=auth(f.owner),
        )
        assert r.status_code == 204
    elif how == "just us":
        await db_session.execute(update(Entry).where(Entry.id == HIDDEN).values(status="just_us"))
    elif how == "entry in the trash":
        await db_session.execute(update(Entry).where(Entry.id == HIDDEN).values(deleted_at=now))
    elif how == "owner deletes account":  # the diary itself stays as it is for a week
        gone = update(User).where(User.id == f.owner.id)
        await db_session.execute(gone.values(deleted_at=now, hard_delete_after=now))
    else:
        await db_session.execute(
            update(Diary).where(Diary.id == f.diary_id).values(deleted_at=now)
        )
    await db_session.commit()
    assert await _closed(client, db_session, f, before)


async def test_what_they_may_do_to_it(client, db_session, f):  # noqa: F811
    await _add_entry(db_session, f, "published")
    await _tag(db_session, f, f.eve)
    ids = {**PATH_IDS, "photo_id": f.photo_id}
    allowed = {}
    for method, path in _routes(client):
        if "{entry_id}" in path and method != "GET":
            r = await client.request(
                method, path.format(**ids), headers=auth(f.eve), json=BODIES.get((method, path))
            )
            if r.status_code != 404:
                allowed[f"{method} {path}"] = r.status_code
    assert allowed == {
        "PUT /v1/entries/{entry_id}/reaction": 200,
        "DELETE /v1/entries/{entry_id}/reaction": 200,
        "POST /v1/entries/{entry_id}/comments": 201,
        "POST /v1/entries/{entry_id}/talk/seen": 204,  # stores nothing: they don't own it
    }


async def test_what_they_read(client, db_session, f):  # noqa: F811
    await _add_entry(db_session, f, "published")
    await _tag(db_session, f, f.eve)
    entry = (await client.get(f"/v1/entries/{HIDDEN}", headers=auth(f.eve))).json()
    assert (entry["tagged"], entry["can_edit"]) == (True, False)
    assert entry["body_markdown"] == "A hard day."
    assert entry["owner"]["name"] == "Sam"
    assert [p["id"] for p in entry["photos"]] == [f.photo_id]
    assert not {"child_age", "diary_id", "events", "plan", "status"} & entry.keys()
    talk = (await client.get(f"/v1/entries/{HIDDEN}/talk", headers=auth(f.eve))).json()
    assert talk["diary_name"] is None
    assert [c["author"]["name"] for c in talk["comments"]] == ["Mary", "Uma"]  # before the tag
    assert talk["guests"] == []  # nobody but herself
    # Someone in the diary keeps the entry as it was, tagged or not.
    await _tag(db_session, f, f.mary)
    hers = (await client.get(f"/v1/entries/{HIDDEN}", headers=auth(f.mary))).json()
    assert hers["diary_id"] == str(f.diary_id)
    talk = (await client.get(f"/v1/entries/{HIDDEN}/talk", headers=auth(f.mary))).json()
    assert (talk["diary_name"], talk["guests"]) == ("Nora's Diary", ["Eve"])


async def test_a_photo_opens_through_the_tagged_entry_only(client, db_session, f):  # noqa: F811
    """The same photo is in an entry just for the two of them; another is only there."""
    await _add_entry(db_session, f, "published")
    private = await published(db_session, f.diary, "Private")
    private.status = "just_us"
    other = await upload_photo(
        client, auth(f.owner), jpeg_with_exif(taken="2025:09:01 10:00:00")
    )
    for photo_id in (f.photo_id, other):
        photo = SimpleNamespace(id=photo_id)
        await make_entry_photo(db_session, entry=private, photo=photo)
    await db_session.commit()
    await _tag(db_session, f, f.eve)
    await _tag(db_session, f, f.eve, private.id)

    async def status(photo_id):
        return (await client.get(f"/v1/photos/{photo_id}", headers=auth(f.eve))).status_code

    assert (await status(f.photo_id), await status(other)) == (200, 404)


async def test_a_tagged_friends_picture_beside_their_name(client, db_session, f):  # noqa: F811
    """Mary, in the diary, sees the picture of Eve, tagged; and Eve sees Sam's, whose entry it
    is. Ana gets neither once the tag is gone."""
    await _add_entry(db_session, f, "published")
    await _tag(db_session, f, f.eve)
    for who in (f.eve, f.owner):
        r = await client.put(
            "/v1/auth/me/avatar",
            content=jpeg_with_exif(),
            headers={**auth(who), "Content-Type": "image/jpeg"},
        )
        assert r.status_code == 200, r.text

    async def sees(who, whose: User) -> bool:
        r = await client.get(f"/v1/people/{whose.id}/avatar", headers=auth(who))
        return r.status_code == 200

    assert await sees(f.mary, f.eve) and await sees(f.eve, f.owner)
    await comment(db_session, await db_session.get(Entry, HIDDEN), f.eve)
    r = await client.post(
        f"/v1/entries/{HIDDEN}/tags/remove", json={"user_id": str(f.eve.id)}, headers=auth(f.owner)
    )
    assert r.status_code == 204
    assert not await sees(f.mary, f.eve) and not await sees(f.eve, f.owner)


async def test_a_picture_goes_with_that_persons_own_tag(client, db_session, f):  # noqa: F811
    """Kate is still tagged and has commented: that is no reason to see Eve's picture."""
    await _add_entry(db_session, f, "published")
    kate = await make_user(db_session, display_name="Kate")
    entry = await db_session.get(Entry, HIDDEN)
    for who in (f.eve, kate):
        await _tag(db_session, f, who)
        await comment(db_session, entry, who)
    r = await client.put(
        "/v1/auth/me/avatar",
        content=jpeg_with_exif(),
        headers={**auth(f.eve), "Content-Type": "image/jpeg"},
    )
    assert r.status_code == 200, r.text
    picture = f"/v1/people/{f.eve.id}/avatar"
    assert (await client.get(picture, headers=auth(f.mary))).status_code == 200
    r = await client.post(
        f"/v1/entries/{HIDDEN}/tags/remove", json={"user_id": str(f.eve.id)}, headers=auth(f.owner)
    )
    assert r.status_code == 204
    for who in (f.mary, kate):
        assert (await client.get(picture, headers=auth(who))).status_code == 404
