"""Who last looked at a diary, for its owner on Plus and Family: what moves the day, who may
see it, and what the answer holds."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.core.security import create_access_token
from app.models import DiaryPermission, EntryPhoto, User
from app.services.last_looked import BEFORE_COUNTING, diary_day, record_look
from tests.fixtures.factories import make_diary, make_entry, make_photo, make_user
from tests.integration.sharing_helpers import accept, invite, make_shared_diary, register

ZONE = "America/New_York"  # make_diary's default


def _auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(str(user.id))}"}


async def _share(db, diary, user, role="viewer") -> None:
    db.add(DiaryPermission(diary_id=diary.id, user_id=user.id, role=role))
    await db.commit()


async def _published(db, diary, ago: timedelta):
    e = await make_entry(db, diary, status="published")
    e.published_at = datetime.now(UTC) - ago
    await db.commit()
    return e


async def _day(db, diary, user) -> date | None:
    return await db.scalar(
        select(DiaryPermission.last_looked_on).where(
            DiaryPermission.diary_id == diary.id, DiaryPermission.user_id == user.id
        )
    )


async def _set_day(db, diary, user, day: date | None) -> None:
    await db.execute(
        update(DiaryPermission)
        .where(DiaryPermission.diary_id == diary.id, DiaryPermission.user_id == user.id)
        .values(last_looked_on=day)
    )
    await db.commit()


async def _said(client, owner, diary) -> dict[str, str | None]:
    r = await client.get(f"/v1/diaries/{diary.id}/permissions", headers=_auth(owner))
    assert r.status_code == 200, r.text
    return {m["user_id"]: m["last_looked"] for m in r.json()}


@pytest.fixture
async def family(client, db_session):
    owner = await make_user(db_session, display_name="Sam", subscription_tier="plus")
    member = await make_user(db_session, display_name="Mary")
    diary = await make_diary(db_session, owner)
    await _share(db_session, diary, member)
    return owner, member, diary


async def test_not_yet_until_they_open_the_diary(client, db_session, family):
    owner, member, diary = family
    assert await _said(client, owner, diary) == {str(member.id): "not_yet"}
    r = await client.post(f"/v1/diaries/{diary.id}/entries/seen", headers=_auth(member))
    assert r.status_code == 204
    assert await _said(client, owner, diary) == {str(member.id): "today"}
    assert await _day(db_session, diary, member) == diary_day(ZONE, datetime.now(UTC))


async def test_opening_one_entry_counts_and_leaves_the_others_new(client, db_session, family):
    owner, member, diary = family
    new = await _published(db_session, diary, timedelta(hours=1))
    r = await client.post(f"/v1/diaries/{diary.id}/looked", headers=_auth(member))
    assert r.status_code == 204
    assert await _said(client, owner, diary) == {str(member.id): "today"}
    feed = (await client.get("/v1/feed", headers=_auth(member))).json()
    assert feed["new_entry_ids"] == [str(new.id)]


async def test_the_feed_counts_only_for_diaries_on_its_first_page(client, db_session, family):
    owner, member, diary = family
    quiet = await make_diary(db_session, owner, name="Quiet")
    empty = await make_diary(db_session, owner, name="Empty")
    for d in (quiet, empty):
        await _share(db_session, d, member)
    for n in range(10):
        await _published(db_session, diary, timedelta(hours=n + 1))
    await _published(db_session, quiet, timedelta(days=30))  # the eleventh: on the next page
    feed = (await client.get("/v1/feed", headers=_auth(member))).json()
    assert {e["diary_id"] for e in feed["entries"]} == {str(diary.id)}
    r = await client.post("/v1/feed/seen", json={"up_to": feed["as_of"]}, headers=_auth(member))
    assert r.status_code == 204
    assert await _said(client, owner, diary) == {str(member.id): "today"}
    assert await _said(client, owner, quiet) == {str(member.id): "not_yet"}
    assert await _said(client, owner, empty) == {str(member.id): "not_yet"}


async def test_new_photos_bring_a_diary_onto_the_first_page(client, db_session, family):
    """The Feed's own order: photos added since put an old entry back on top."""
    owner, member, diary = family
    quiet = await make_diary(db_session, owner, name="Quiet")
    await _share(db_session, quiet, member)
    for n in range(10):
        await _published(db_session, diary, timedelta(hours=n + 1))
    old = await _published(db_session, quiet, timedelta(days=30))
    photo = await make_photo(db_session, user=owner)
    db_session.add(EntryPhoto(entry_id=old.id, photo_id=photo.id, added_at=datetime.now(UTC)))
    await db_session.commit()
    feed = (await client.get("/v1/feed", headers=_auth(member))).json()
    assert feed["entries"][0]["id"] == str(old.id)
    await client.post("/v1/feed/seen", json={"up_to": feed["as_of"]}, headers=_auth(member))
    assert await _said(client, owner, quiet) == {str(member.id): "today"}


async def test_someone_from_before_is_not_called_not_yet(client, db_session, family):
    owner, member, diary = family
    await _set_day(db_session, diary, member, BEFORE_COUNTING)
    assert await _said(client, owner, diary) == {str(member.id): None}
    await client.post(f"/v1/diaries/{diary.id}/looked", headers=_auth(member))
    assert await _said(client, owner, diary) == {str(member.id): "today"}


async def test_only_the_person_who_looked(client, db_session, family):
    owner, member, diary = family
    other = await make_user(db_session, display_name="Joe")
    await _share(db_session, diary, other)
    await client.post(f"/v1/diaries/{diary.id}/looked", headers=_auth(member))
    # The owner's own visits are nobody's look.
    await client.post(f"/v1/diaries/{diary.id}/looked", headers=_auth(owner))
    await client.post(f"/v1/diaries/{diary.id}/entries/seen", headers=_auth(owner))
    assert await _said(client, owner, diary) == {
        str(member.id): "today",
        str(other.id): "not_yet",
    }


async def test_the_day_never_moves_back(db_session, family):
    _, member, diary = family
    now = datetime.now(UTC)
    await record_look(db_session, member.id, {diary.id: ZONE}, now)
    await record_look(db_session, member.id, {diary.id: ZONE}, now - timedelta(days=3))
    await db_session.commit()
    assert await _day(db_session, diary, member) == diary_day(ZONE, now)


async def test_the_answer_is_a_word_never_a_date(client, db_session, family):
    owner, member, diary = family
    day = diary_day(ZONE, datetime.now(UTC)) - timedelta(days=40)
    await _set_day(db_session, diary, member, day)
    r = await client.get(f"/v1/diaries/{diary.id}/permissions", headers=_auth(owner))
    assert set(r.json()[0]) == {
        "user_id",
        "name",
        "email",
        "role",
        "effective_role",
        "last_looked",
    }
    assert r.json()[0]["last_looked"] == "before_this_month"
    assert str(day.year) not in r.text.replace(str(member.id), "").replace(member.email, "")


async def test_free_gets_nothing_and_a_plan_change_counts_at_once(client, db_session, family):
    owner, member, diary = family
    await client.post(f"/v1/diaries/{diary.id}/looked", headers=_auth(member))
    for tier, said in (("free", None), ("family", "today"), ("free", None), ("plus", "today")):
        await db_session.execute(
            update(User).where(User.id == owner.id).values(subscription_tier=tier)
        )
        await db_session.commit()
        assert await _said(client, owner, diary) == {str(member.id): said}, tier


async def test_the_members_own_plan_changes_nothing(client, db_session):
    owner = await make_user(db_session, display_name="Sam")  # Free
    member = await make_user(db_session, subscription_tier="family")
    diary = await make_diary(db_session, owner)
    await _share(db_session, diary, member)
    await client.post(f"/v1/diaries/{diary.id}/looked", headers=_auth(member))
    assert await _said(client, owner, diary) == {str(member.id): None}


async def test_changing_a_role_follows_the_same_rule(client, db_session, family):
    owner, member, diary = family
    path = f"/v1/diaries/{diary.id}/permissions/{member.id}"
    r = await client.patch(path, json={"role": "viewer"}, headers=_auth(owner))
    assert r.json()["last_looked"] == "not_yet"
    await db_session.execute(
        update(User).where(User.id == owner.id).values(subscription_tier="free")
    )
    await db_session.commit()
    r = await client.patch(path, json={"role": "viewer"}, headers=_auth(owner))
    assert r.json()["last_looked"] is None


async def test_nobody_but_the_owner_sees_it(client, db_session):
    owner = await make_user(db_session, display_name="Sam", subscription_tier="family")
    editor, viewer, outsider = [await make_user(db_session) for _ in range(3)]
    diary = await make_diary(db_session, owner)
    await _share(db_session, diary, editor, role="editor")
    await _share(db_session, diary, viewer)
    path = f"/v1/diaries/{diary.id}"
    for user, status in ((editor, 403), (viewer, 403), (outsider, 404)):
        assert (await client.get(f"{path}/permissions", headers=_auth(user))).status_code == status
    for user in (editor, viewer):
        for url in (path, "/v1/diaries", "/v1/feed", "/v1/feed/summary"):
            r = await client.get(url, headers=_auth(user))
            assert r.status_code == 200
            assert "looked" not in r.text


async def test_looked_needs_access(client, db_session, family):
    _, _, diary = family
    outsider = await make_user(db_session)
    path = f"/v1/diaries/{diary.id}/looked"
    assert (await client.post(path)).status_code == 401
    assert (await client.post(path, headers=_auth(outsider))).status_code == 404


async def test_leaving_forgets_the_day(client):
    owner, diary_id = await make_shared_diary(client, "ll-owner@example.com", tier="plus")
    mom = await register(client, "ll-mom@example.com")
    people = f"/v1/diaries/{diary_id}/permissions"

    async def join() -> dict:
        inv = await invite(client, owner, diary_id, "ll-mom@example.com")
        assert (await accept(client, mom, inv["token"])).status_code == 200
        return (await client.get(people, headers=owner)).json()[0]

    joined = await join()
    assert joined["last_looked"] == "not_yet"
    await client.post(f"/v1/diaries/{diary_id}/looked", headers=mom)
    assert (await client.get(people, headers=owner)).json()[0]["last_looked"] == "today"
    r = await client.delete(f"{people}/{joined['user_id']}", headers=mom)
    assert r.status_code == 204
    assert (await client.get(people, headers=owner)).json() == []
    assert (await join())["last_looked"] == "not_yet"
