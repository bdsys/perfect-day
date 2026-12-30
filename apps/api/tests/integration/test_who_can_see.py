"""Row 152: the list of who can see an entry is who can really open it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, update

from app.models import (
    Diary,
    Entry,
    EntryTag,
    Invitation,
    Photo,
    PhotoShare,
    PhotoShareItem,
    PublicLink,
    User,
)
from app.services.friends import make_friends
from app.services.public_links import revoke_links
from tests.fixtures.factories import make_entry_photo, make_photo, make_user
from tests.integration.talk_helpers import ago, auth, make_family, share

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def f(client, db_session, monkeypatch):
    """Sam's diary: Mary and Ana read it, Uma and Ed edit it. Eve and Leo are outside."""
    monkeypatch.setattr("app.services.photo_shares.queue_shared_photo", lambda rid: None)
    family = await make_family(db_session)
    family.uma = await make_user(db_session, display_name="Uma")
    family.ed = await make_user(db_session, display_name="Ed")
    family.leo = await make_user(db_session, display_name="Leo")
    for editor in (family.uma, family.ed):
        await share(db_session, family.diary, editor, "editor")
    family.photos = []
    for i in range(3):
        photo = await make_photo(db_session, user=family.owner)
        await make_entry_photo(db_session, entry=family.entry, photo=photo, position=i)
        family.photos.append(photo)
    await db_session.commit()
    return family


async def tag(db, f, who, by=None) -> None:
    db.add(EntryTag(entry_id=f.entry.id, user_id=who.id, tagged_by_user_id=(by or f.owner).id))
    await db.commit()


async def set_status(db, f, status: str) -> None:
    await db.execute(update(Entry).where(Entry.id == f.entry.id).values(status=status))
    await db.commit()


async def ask(client, f, who):
    return await client.get(f"/v1/entries/{f.entry.id}/who-can-see", headers=auth(who))


async def seen(client, f, who) -> dict:
    r = await ask(client, f, who)
    assert r.status_code == 200, r.text
    return r.json()


def names(people: list[dict]) -> list[str]:
    return [p["person"]["name"] for p in people]


async def sent(db, f, by, to, photos, *, at=None) -> PhotoShare:
    """Photos of the entry that *to* has; an unopened link when *to* is None."""
    made = at or datetime.now(UTC)
    row = PhotoShare(
        diary_id=f.diary.id,
        entry_id=f.entry.id,
        created_by_user_id=by.id,
        expires_at=made + timedelta(days=7),
        claimed_by_user_id=to.id if to else None,
        claimed_at=made if to else None,
        created_at=made,
    )
    db.add(row)
    await db.flush()
    db.add_all(
        PhotoShareItem(share_id=row.id, position=i, photo_id=p.id) for i, p in enumerate(photos)
    )
    await db.commit()
    return row


@pytest.mark.parametrize("status", ["draft", "just_us", "published"])
async def test_the_list_is_who_can_really_open_it(client, db_session, f, status):
    await tag(db_session, f, f.eve)
    await tag(db_session, f, f.mary)
    await set_status(db_session, f, status)
    everybody = [f.owner, f.mary, f.ana, f.uma, f.ed, f.eve, f.leo]
    can_open = set()
    for person in everybody:
        r = await client.get(f"/v1/entries/{f.entry.id}", headers=auth(person))
        if r.status_code == 200:
            can_open.add(person.display_name)

    out = await seen(client, f, f.owner)
    published = status == "published"
    listed = {out["owner"]["name"]}
    listed |= {m["person"]["name"] for m in out["members"] if published or m["can_edit"]}
    listed |= set(names(out["outside"])) if published else set()
    assert listed == can_open
    assert out["status"] == status
    assert out["people"] == (len(can_open) if published else None)
    # Tagged, and not able to see it now: still listed, so that the tag can be taken off.
    assert names(out["outside"]) == ["Eve"]
    assert out["outside"][0]["can_see_now"] is published


async def test_an_editor_whose_owner_left_family_reads_like_the_others(client, db_session, f):
    await db_session.execute(
        update(User).where(User.id == f.owner.id).values(subscription_tier="plus")
    )
    await db_session.commit()
    out = await seen(client, f, f.owner)
    assert {m["person"]["name"]: m["can_edit"] for m in out["members"]} == dict.fromkeys(
        ["Ana", "Ed", "Mary", "Uma"], False
    )
    assert (await ask(client, f, f.uma)).status_code == 404


async def test_an_editor_gets_a_number_not_names(client, db_session, f):
    db_session.add(
        Invitation(
            diary_id=f.diary.id,
            invited_email="aunt@example.com",
            role="viewer",
            token="x" * 64,
            expires_at=datetime.now(UTC) + timedelta(days=7),
        )
    )
    await db_session.commit()
    mine = await seen(client, f, f.owner)
    assert (mine["others"], mine["invited"], mine["people"]) == (4, 1, 5)

    r = await ask(client, f, f.uma)
    out = r.json()
    assert (out["owner"]["name"], out["members"], out["invited"]) == ("Sam", None, 0)
    assert (out["others"], out["people"]) == (3, 5)
    for name in ("Mary", "Ana", "Ed", "example.com"):
        assert name not in r.text
    assert "example.com" not in (await ask(client, f, f.owner)).text


async def test_who_tagged_them(client, db_session, f):
    await tag(db_session, f, f.eve, by=f.uma)
    await tag(db_session, f, f.leo, by=f.owner)

    async def by(who):
        out = await seen(client, f, who)
        return {o["person"]["name"]: (o["tagged_by"], o["by_you"]) for o in out["outside"]}

    assert await by(f.owner) == {"Eve": ("Uma", False), "Leo": ("Sam", True)}
    assert await by(f.uma) == {"Eve": ("Uma", True), "Leo": ("Sam", False)}
    # Ed isn't told that Uma is in the diary: only the owner sees who is.
    assert await by(f.ed) == {"Eve": (None, False), "Leo": ("Sam", False)}


async def test_somebody_tagged_who_joined_is_listed_once(client, db_session, f):
    await tag(db_session, f, f.eve)
    assert (await seen(client, f, f.owner))["people"] == 6
    await share(db_session, f.diary, f.eve)
    out = await seen(client, f, f.owner)
    assert (names(out["outside"]), out["people"]) == ([], 6)
    assert "Eve" in names(out["members"])


async def test_an_account_being_deleted_is_not_listed(client, db_session, f):
    await tag(db_session, f, f.eve)
    now = datetime.now(UTC)
    await db_session.execute(
        update(User)
        .where(User.id.in_([f.eve.id, f.mary.id]))
        .values(deleted_at=now, hard_delete_after=now + timedelta(days=30))
    )
    await db_session.commit()
    out = await seen(client, f, f.owner)
    assert names(out["outside"]) == []
    assert "Mary" not in names(out["members"])
    assert (out["people"], out["others"]) == (4, 3)


async def test_photos_are_counted_once_for_each_person(client, db_session, f):
    a, b, c = f.photos
    await sent(db_session, f, f.owner, f.eve, [a, b], at=ago(days=60))
    await sent(db_session, f, f.uma, f.eve, [b, c])
    await sent(db_session, f, f.owner, f.leo, [a])
    out = await seen(client, f, f.owner)
    assert out["sent"] == [
        {"name": "Eve", "photos": 3, "share_id": None},
        {"name": "Leo", "photos": 1, "share_id": None},
    ]
    assert out["people"] == 5  # their own copies: not the entry


async def test_photos_sent_to_a_deleted_account_have_no_name(client, db_session, f):
    await sent(db_session, f, f.owner, f.eve, f.photos)
    await db_session.execute(delete(User).where(User.id == f.eve.id))
    await db_session.commit()
    out = await seen(client, f, f.owner)
    assert out["sent"] == [{"name": None, "photos": 3, "share_id": None}]


async def test_an_unopened_link_is_listed_until_it_is_turned_off(client, db_session, f):
    body = {"photo_ids": [str(f.photos[0].id)]}
    r = await client.post(
        f"/v1/entries/{f.entry.id}/photo-shares", json=body, headers=auth(f.owner)
    )
    link = r.json()["id"]
    waiting = {"name": None, "photos": 1, "share_id": link}
    assert (await seen(client, f, f.owner))["sent"] == [waiting]
    assert (await seen(client, f, f.uma))["sent"] == [waiting]
    await revoke_links(db_session, kind="photo_share", target_id=link)
    await db_session.commit()
    assert (await seen(client, f, f.owner))["sent"] == []


async def test_a_link_past_its_week_is_not_listed(client, db_session, f):
    row = await sent(db_session, f, f.owner, None, f.photos, at=ago(days=8))
    db_session.add(
        PublicLink(
            diary_id=f.diary.id,
            kind="photo_share",
            target_id=row.id,
            token_hash="y" * 64,
            token_encrypted=b"y",
        )
    )
    await db_session.commit()
    assert (await seen(client, f, f.owner))["sent"] == []


async def test_an_editor_sees_older_sends_only_if_they_sent_them(client, db_session, f):
    await sent(db_session, f, f.owner, f.eve, f.photos, at=ago(days=60))
    await sent(db_session, f, f.uma, f.leo, f.photos, at=ago(days=60))
    assert [s["name"] for s in (await seen(client, f, f.uma))["sent"]] == ["Leo"]
    assert [s["name"] for s in (await seen(client, f, f.ed))["sent"]] == []
    await sent(db_session, f, f.owner, f.eve, f.photos[:1])
    assert (await seen(client, f, f.ed))["sent"] == [{"name": "Eve", "photos": 1, "share_id": None}]


async def test_readers_and_tagged_friends_get_404(client, db_session, f):
    await tag(db_session, f, f.eve)
    assert (await ask(client, f, f.owner)).status_code == 200
    for person in (f.mary, f.eve, f.leo):
        assert (await ask(client, f, person)).status_code == 404
    await db_session.execute(
        update(Diary).where(Diary.id == f.diary.id).values(deleted_at=datetime.now(UTC))
    )
    await db_session.commit()
    assert (await ask(client, f, f.owner)).status_code == 404


async def test_it_reads_a_friends_tag_made_by_name(client, db_session, f):
    """End to end: tagged through the API, listed, taken off, closed."""
    await make_friends(db_session, f.owner.id, f.eve.id)
    await db_session.commit()
    url = f"/v1/entries/{f.entry.id}/tags"
    body = {"user_id": str(f.eve.id)}
    assert (await client.post(url, json=body, headers=auth(f.owner))).status_code == 200
    assert names((await seen(client, f, f.owner))["outside"]) == ["Eve"]
    r = await client.post(f"{url}/remove", json=body, headers=auth(f.uma))
    assert r.status_code == 204
    assert (await seen(client, f, f.owner))["outside"] == []


async def test_while_the_owner_deletes_their_account_only_editors_and_readers_count(
    client, db_session, f
):
    await tag(db_session, f, f.eve)
    now = datetime.now(UTC)
    await db_session.execute(
        update(User)
        .where(User.id == f.owner.id)
        .values(deleted_at=now, hard_delete_after=now + timedelta(days=7))
    )
    await db_session.commit()
    can_open = 0
    for person in (f.owner, f.mary, f.ana, f.uma, f.ed, f.eve):
        r = await client.get(f"/v1/entries/{f.entry.id}", headers=auth(person))
        can_open += r.status_code == 200
    out = await seen(client, f, f.uma)
    assert out["people"] == can_open == 4
    assert [o["can_see_now"] for o in out["outside"]] == [False]


async def test_photos_erased_since_still_count(client, db_session, f):
    await sent(db_session, f, f.owner, f.eve, f.photos)
    await db_session.execute(delete(Photo).where(Photo.id == f.photos[0].id))
    await db_session.commit()
    assert (await seen(client, f, f.owner))["sent"][0]["photos"] == 3


async def test_a_tag_comes_off_an_entry_in_the_trash(client, db_session, f):
    """Restored, the entry would open to them again."""
    await tag(db_session, f, f.eve)
    await db_session.execute(
        update(Entry).where(Entry.id == f.entry.id).values(deleted_at=datetime.now(UTC))
    )
    await db_session.commit()

    async def untag(who):
        url = f"/v1/entries/{f.entry.id}/tags/remove"
        return await client.post(url, json={"user_id": str(f.eve.id)}, headers=auth(who))

    assert (await untag(f.mary)).status_code == 404
    assert (await untag(f.uma)).status_code == 204
    r = await untag(f.uma)
    assert (r.status_code, r.json()["error"]["message"]) == (404, "not_tagged")
