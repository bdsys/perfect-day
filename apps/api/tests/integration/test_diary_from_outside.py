"""Row 152: everybody from outside a diary who is tagged in it, and closing it to one of them."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import func, select, update

from app.models import Entry, EntryTag, User
from app.services.friends import are_friends, make_friends
from app.services.read_only import is_diary_read_only
from tests.fixtures.factories import make_diary, make_user
from tests.integration.talk_helpers import ago, auth, make_family, published, share

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def f(client, db_session):
    """Sam's diary: Mary reads it, Uma edits it. Eve and Leo are outside."""
    family = await make_family(db_session)
    family.uma = await make_user(db_session, display_name="Uma")
    family.leo = await make_user(db_session, display_name="Leo")
    await share(db_session, family.diary, family.uma, "editor")
    return family


async def tag(db, entry, who, by) -> None:
    db.add(EntryTag(entry_id=entry.id, user_id=who.id, tagged_by_user_id=by.id))
    await db.commit()


async def entry_on(db, diary, day: date, title: str, status: str = "published") -> Entry:
    entry = await published(db, diary, title=title)
    entry.entry_date, entry.status = day, status
    await db.commit()
    return entry


async def ask(client, f, who):
    return await client.get(f"/v1/diaries/{f.diary.id}/outside", headers=auth(who))


async def remove(client, f, who, person):
    return await client.post(
        f"/v1/diaries/{f.diary.id}/outside/remove",
        json={"user_id": str(person.id)},
        headers=auth(who),
    )


async def listed(client, f) -> dict[str, list[tuple[str, bool]]]:
    r = await ask(client, f, f.owner)
    assert r.status_code == 200, r.text
    assert "@" not in r.text
    return {
        p["person"]["name"]: [(e["title"], e["can_see_now"]) for e in p["entries"]]
        for p in r.json()
    }


async def test_everybody_from_outside_by_name_newest_day_first(client, db_session, f):
    zoo = await entry_on(db_session, f.diary, date(2026, 3, 1), "Zoo")
    lake = await entry_on(db_session, f.diary, date(2026, 5, 1), "Lake")
    plan = await entry_on(db_session, f.diary, date(2026, 4, 1), "Party plan", "draft")
    ours = await entry_on(db_session, f.diary, date(2026, 2, 1), "Ours", "just_us")
    for entry in (zoo, lake, plan, ours):
        await tag(db_session, entry, f.leo, f.owner)
    await tag(db_session, zoo, f.eve, f.uma)  # an editor's tag too
    await tag(db_session, zoo, f.mary, f.owner)  # in the diary: not from outside
    out = await listed(client, f)
    assert list(out) == ["Eve", "Leo"]
    assert out["Eve"] == [("Zoo", True)]
    assert out["Leo"] == [("Lake", True), ("Party plan", False), ("Zoo", True), ("Ours", False)]


async def test_not_the_trash_nor_an_account_being_deleted(client, db_session, f):
    await tag(db_session, f.entry, f.eve, f.owner)
    await tag(db_session, f.entry, f.leo, f.owner)
    now = datetime.now(UTC)
    await db_session.execute(update(User).where(User.id == f.leo.id).values(deleted_at=now))
    await db_session.commit()
    assert list(await listed(client, f)) == ["Eve"]
    await db_session.execute(update(Entry).where(Entry.id == f.entry.id).values(deleted_at=now))
    await db_session.commit()
    assert await listed(client, f) == {}


async def test_remove_closes_this_diary_and_no_other(client, db_session, f):
    await make_friends(db_session, f.owner.id, f.eve.id)
    second = await published(db_session, f.diary, title="Lake")
    other = await published(db_session, await make_diary(db_session, f.owner, name="Travels"))
    for entry in (f.entry, second, other):
        await tag(db_session, entry, f.eve, f.owner)
    await tag(db_session, f.entry, f.leo, f.owner)

    async def opens(entry) -> bool:
        r = await client.get(f"/v1/entries/{entry.id}", headers=auth(f.eve))
        return r.status_code == 200

    assert [await opens(e) for e in (f.entry, second, other)] == [True] * 3
    assert (await remove(client, f, f.owner, f.eve)).status_code == 204
    assert [await opens(e) for e in (f.entry, second, other)] == [False, False, True]
    assert list(await listed(client, f)) == ["Leo"]
    assert await are_friends(db_session, f.owner.id, f.eve.id)
    assert (await remove(client, f, f.owner, f.eve)).status_code == 404


async def test_it_is_only_the_owners(client, db_session, f):
    await tag(db_session, f.entry, f.eve, f.owner)
    assert (await ask(client, f, f.owner)).status_code == 200
    for person in (f.uma, f.mary, f.eve, f.leo):
        assert (await ask(client, f, person)).status_code == 404
        assert (await remove(client, f, person, f.eve)).status_code == 404
    assert await db_session.scalar(select(func.count()).select_from(EntryTag)) == 1


async def test_it_works_in_a_diary_that_is_read_only_now(client, db_session, f):
    """On Free the owner keeps the diary they have had longest; the other can only be read."""
    older = await make_diary(db_session, f.owner, name="Older")
    older.owned_since = ago(days=700)
    await db_session.execute(
        update(User).where(User.id == f.owner.id).values(subscription_tier="free")
    )
    await tag(db_session, f.entry, f.eve, f.owner)
    assert await is_diary_read_only(db_session, f.diary)
    assert list(await listed(client, f)) == ["Eve"]
    assert (await remove(client, f, f.owner, f.eve)).status_code == 204


async def test_somebody_who_joined_since_is_not_removed_from_outside(client, db_session, f):
    """They would keep every published entry, and only lose their tags."""
    await tag(db_session, f.entry, f.eve, f.owner)
    await share(db_session, f.diary, f.eve)
    r = await remove(client, f, f.owner, f.eve)
    assert (r.status_code, r.json()["error"]["message"]) == (404, "not_tagged")
    assert await db_session.scalar(select(func.count()).select_from(EntryTag)) == 1
