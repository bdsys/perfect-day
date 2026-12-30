"""The Photos page (row 156): several photos at once, and the deleted ones.

Design: docs/superpowers/specs/2026-12-29-photo-manager-design.md.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import func, select, update

from app.models import (
    AdminStatus,
    DiaryPermission,
    Entry,
    EntryPhoto,
    Photo,
    PhotoShare,
    ReceivedPhoto,
    User,
)
from app.services.erasing import SINCE_KEY
from app.services.friends import make_friends
from app.services.tier import PLAN_LIMITS
from tests.fixtures.factories import (
    make_diary,
    make_entry,
    make_entry_photo,
    make_photo,
    make_user,
    mark_due_for_hard_delete,
)
from tests.integration.photo_helpers import jpeg_with_exif, upload_photo
from tests.integration.talk_helpers import auth, make_family, share
from tests.integration.test_bell import _bell


@pytest.fixture(autouse=True)
def refreshed(monkeypatch) -> list[uuid.UUID]:
    """The entries whose place was queued to be worked out again."""
    seen: list[uuid.UUID] = []
    monkeypatch.setattr(
        "app.workers.tasks.queue_location_refresh", lambda eid, **_: seen.append(eid)
    )
    return seen


@pytest.fixture
async def f(db_session):
    """Sam owns Nora's Diary, Uma edits it, Mary and Ana view it."""
    f = await make_family(db_session)
    f.uma = await make_user(db_session, display_name="Uma")
    await share(db_session, f.diary, f.uma, role="editor")
    return f


async def _photos(db, user: User, n: int = 1, entry: Entry | None = None, **kw) -> list[Photo]:
    photos = [await make_photo(db, user=user, **kw) for _ in range(n)]
    if entry is not None:
        for p in photos:
            await make_entry_photo(db, entry=entry, photo=p)
    await db.commit()
    return photos


def _ids(photos) -> list[str]:
    return [str(getattr(p, "id", p)) for p in photos]


async def _post(client, who, what: str, photos):
    return await client.post(
        f"/v1/photos/{what}", json={"photo_ids": _ids(photos)}, headers=auth(who)
    )


async def _library(client, who) -> dict[str, dict]:
    r = await client.get("/v1/photos", headers=auth(who))
    assert r.status_code == 200, r.text
    return {p["id"]: p for p in r.json()}


async def _deleted(client, who) -> list[dict]:
    r = await client.get("/v1/photos/deleted", headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()


async def _on_entry(db, entry: Entry) -> set[str]:
    rows = await db.scalars(select(EntryPhoto.photo_id).where(EntryPhoto.entry_id == entry.id))
    return {str(i) for i in rows}


async def _set_status(db, entry: Entry, status: str) -> None:
    await db.execute(update(Entry).where(Entry.id == entry.id).values(status=status))
    await db.commit()


def _limit(monkeypatch, tier: str, **limits) -> None:
    monkeypatch.setitem(PLAN_LIMITS, tier, replace(PLAN_LIMITS[tier], **limits))


# --- What a photo is on -------------------------------------------------------------------


async def test_the_library_says_on_how_many_entries_a_photo_is(client, db_session, f):
    zoo = await make_entry(db_session, f.diary, status="published")
    ours = await make_entry(db_session, f.diary, status="just_us")
    trash = await make_entry(db_session, f.diary, status="published")
    trash.deleted_at = datetime.now(UTC)
    both, (alone,) = await _photos(db_session, f.owner, 1, zoo), await _photos(db_session, f.owner)
    await make_entry_photo(db_session, entry=ours, photo=both[0])
    await make_entry_photo(db_session, entry=trash, photo=alone)
    await db_session.commit()
    seen = await _library(client, f.owner)
    assert (seen[str(both[0].id)]["entries"], seen[str(both[0].id)]["just_us"]) == (2, True)
    assert (seen[str(alone.id)]["entries"], seen[str(alone.id)]["just_us"]) == (0, False)


async def test_an_entry_hidden_from_the_uploader_is_not_counted(client, db_session, f):
    """Mary's photo is on an entry that the parents have since kept to themselves."""
    entry = await make_entry(db_session, f.diary, status="published")
    (photo,) = await _photos(db_session, f.mary, 1, entry)
    assert (await _library(client, f.mary))[str(photo.id)]["entries"] == 1
    await _set_status(db_session, entry, "just_us")
    seen = (await _library(client, f.mary))[str(photo.id)]
    assert (seen["entries"], seen["just_us"]) == (0, False)


async def test_an_entry_of_a_diary_they_left_is_not_counted(client, db_session, f):
    entry = await make_entry(db_session, f.diary, status="published")
    (photo,) = await _photos(db_session, f.mary, 1, entry)
    await db_session.execute(
        DiaryPermission.__table__.delete().where(DiaryPermission.user_id == f.mary.id)
    )
    await db_session.commit()
    assert (await _library(client, f.mary))[str(photo.id)]["entries"] == 0


# --- Deleting several ---------------------------------------------------------------------


async def test_several_are_deleted_at_once(client, db_session, f, refreshed):
    entry = await make_entry(db_session, f.diary)
    gone = await _photos(db_session, f.owner, 3, entry)
    (stays,) = await _photos(db_session, f.owner)
    r = await _post(client, f.owner, "delete", gone)
    assert r.status_code == 204, r.text
    assert set(await _library(client, f.owner)) == {str(stays.id)}
    assert refreshed == [entry.id]  # once, not once for each photo


async def test_all_or_none_are_deleted(client, db_session, f):
    mine = await _photos(db_session, f.owner, 2)
    theirs = await _photos(db_session, f.mary)
    r = await _post(client, f.owner, "delete", mine + theirs)
    assert (r.status_code, set(await _library(client, f.owner))) == (404, set(_ids(mine)))
    assert set(await _library(client, f.mary)) == set(_ids(theirs))


async def test_one_deleted_in_another_tab_does_not_stop_the_rest(client, db_session, f):
    first, second = await _photos(db_session, f.owner, 2)
    assert (await _post(client, f.owner, "delete", [first])).status_code == 204
    when = (await _deleted(client, f.owner))[0]["deleted_at"]
    assert (await _post(client, f.owner, "delete", [first, second])).status_code == 204
    kept = {p["id"]: p["deleted_at"] for p in await _deleted(client, f.owner)}
    assert len(kept) == 2 and kept[str(first.id)] == when  # its 30 days don't start again


async def test_a_photo_somebody_sent_is_not_in_the_library(client, db_session, f):
    (photo,) = await _photos(db_session, f.owner, source="shared")
    db_session.add(
        ReceivedPhoto(user_id=f.owner.id, photo_id=photo.id, from_name="Ana", status="ready")
    )
    await db_session.commit()
    assert (await _post(client, f.owner, "delete", [photo])).status_code == 404


@pytest.mark.parametrize("what", ["delete", "restore"])
@pytest.mark.parametrize("n", [0, 201])
async def test_how_many_at_once(client, f, what, n):
    r = await _post(client, f.owner, what, [uuid.uuid4() for _ in range(n)])
    assert r.status_code == 422


# --- Recently deleted ---------------------------------------------------------------------


async def test_deleted_photos_are_listed_with_the_day_they_go(client, db_session, f):
    old, new = await _photos(db_session, f.owner, 2)
    await _photos(db_session, f.owner)  # one that stays
    await _post(client, f.owner, "delete", [old])
    await _post(client, f.owner, "delete", [new])
    listed = await _deleted(client, f.owner)
    assert [p["id"] for p in listed] == _ids([new, old])
    at, goes = (datetime.fromisoformat(listed[0][k]) for k in ("deleted_at", "erases_at"))
    assert goes - at >= timedelta(days=30)
    assert await _deleted(client, f.mary) == []


async def test_only_its_owner_sees_a_deleted_picture(
    client, db_session, f, s3_client, photos_bucket
):
    pid = await upload_photo(client, auth(f.owner), jpeg_with_exif())
    entry = await make_entry(db_session, f.diary, status="published")
    db_session.add(EntryPhoto(entry_id=entry.id, photo_id=uuid.UUID(pid)))
    await db_session.commit()
    url = f"/v1/photos/deleted/{pid}/thumb"
    assert (await client.get(url, headers=auth(f.owner))).status_code == 404  # not deleted
    await _post(client, f.owner, "delete", [pid])
    r = await client.get(url, headers=auth(f.owner))
    assert (r.status_code, r.headers["content-type"]) == (200, "image/jpeg")
    assert r.headers["cache-control"] == "private, no-store"
    assert (await client.get(url, headers=auth(f.uma))).status_code == 404
    assert (await client.get(f"/v1/photos/{pid}", headers=auth(f.owner))).status_code == 404


# --- Restoring ----------------------------------------------------------------------------


def _said(r) -> dict:
    assert r.status_code == 200, r.text
    return r.json()


async def test_restored_and_back_on_its_entry(client, db_session, f, refreshed):
    entry = await make_entry(db_session, f.diary)
    photos = await _photos(db_session, f.owner, 2, entry)
    await _post(client, f.owner, "delete", photos)
    refreshed.clear()
    said = _said(await _post(client, f.owner, "restore", photos))
    assert said == {"restored": 2, "already_there": 0, "gone": 0, "left_off": 0}
    assert set(await _library(client, f.owner)) == set(_ids(photos))
    shown = await client.get(f"/v1/entries/{entry.id}", headers=auth(f.owner))
    assert {p["id"] for p in shown.json()["photos"]} == set(_ids(photos))
    assert await _deleted(client, f.owner) == [] and refreshed == [entry.id]


async def test_nobody_else_can_restore_it(client, db_session, f):
    photos = await _photos(db_session, f.owner)
    await _post(client, f.owner, "delete", photos)
    said = _said(await _post(client, f.uma, "restore", photos))
    assert said == {"restored": 0, "already_there": 0, "gone": 1, "left_off": 0}
    assert len(await _deleted(client, f.owner)) == 1


async def test_restoring_twice_says_the_same(client, db_session, f):
    photos = await _photos(db_session, f.owner)
    await _post(client, f.owner, "delete", photos)
    both = await asyncio.gather(*(_post(client, f.owner, "restore", photos) for _ in range(2)))
    assert [_said(r)["restored"] for r in both] == [1, 1]


async def test_not_back_on_an_entry_they_cannot_edit_any_more(client, db_session, f):
    entry = await make_entry(db_session, f.diary, status="published")
    photos = await _photos(db_session, f.uma, 1, entry)
    await _post(client, f.uma, "delete", photos)
    await db_session.execute(
        update(DiaryPermission).where(DiaryPermission.user_id == f.uma.id).values(role="viewer")
    )
    await db_session.commit()
    assert _said(await _post(client, f.uma, "restore", photos))["left_off"] == 1
    assert await _on_entry(db_session, entry) == set()
    assert set(await _library(client, f.uma)) == set(_ids(photos))


@pytest.mark.parametrize("hidden", ["just_us", "trash", "left"])
async def test_an_entry_they_may_not_know_about_is_not_mentioned(client, db_session, f, hidden):
    entry = await make_entry(db_session, f.diary, status="published")
    photos = await _photos(db_session, f.mary, 1, entry)
    await _post(client, f.mary, "delete", photos)
    if hidden == "just_us":
        await _set_status(db_session, entry, "just_us")
    elif hidden == "trash":
        await db_session.execute(update(Entry).values(deleted_at=datetime.now(UTC)))
    else:
        await db_session.execute(
            DiaryPermission.__table__.delete().where(DiaryPermission.user_id == f.mary.id)
        )
    await db_session.commit()
    said = _said(await _post(client, f.mary, "restore", photos))
    assert said == {"restored": 1, "already_there": 0, "gone": 0, "left_off": 0}
    assert await _on_entry(db_session, entry) == set()


async def test_an_entry_in_the_trash_keeps_its_photo_for_later(client, db_session, f):
    entry = await make_entry(db_session, f.diary)
    photos = await _photos(db_session, f.owner, 1, entry)
    await _post(client, f.owner, "delete", photos)
    r = await client.delete(f"/v1/entries/{entry.id}", headers=auth(f.owner))
    assert r.status_code == 204
    assert _said(await _post(client, f.owner, "restore", photos))["left_off"] == 0
    r = await client.post(f"/v1/entries/{entry.id}/restore", headers=auth(f.owner))
    assert [p["id"] for p in r.json()["photos"]] == _ids(photos)


async def test_not_back_on_an_entry_that_is_full(client, db_session, f, monkeypatch):
    _limit(monkeypatch, f.owner.subscription_tier, photos_per_entry=2)
    entry = await make_entry(db_session, f.diary)
    gone = await _photos(db_session, f.owner, 2, entry)
    await _post(client, f.owner, "delete", gone)
    (new,) = await _photos(db_session, f.owner, 1, entry)
    said = _said(await _post(client, f.owner, "restore", gone))
    assert (said["restored"], said["left_off"]) == (2, 1)
    on = await _on_entry(db_session, entry)
    assert len(on) == 2 and str(new.id) in on


async def test_no_storage_left_restores_none(client, db_session, f, monkeypatch):
    gone = await _photos(db_session, f.owner, 2, size_bytes=600)
    await _post(client, f.owner, "delete", gone)
    _limit(monkeypatch, f.owner.subscription_tier, storage_bytes=1000)
    r = await _post(client, f.owner, "restore", gone)
    assert (r.status_code, r.json()["detail"]["code"]) == (403, "tier_limit"), r.text
    assert r.json()["detail"]["details"]["source"] == "storage"
    assert len(await _deleted(client, f.owner)) == 2
    assert _said(await _post(client, f.owner, "restore", gone[:1]))["restored"] == 1


async def test_two_restores_at_once_cannot_pass_the_limit(client, db_session, f, monkeypatch):
    gone = await _photos(db_session, f.owner, 2, size_bytes=600)
    await _post(client, f.owner, "delete", gone)
    _limit(monkeypatch, f.owner.subscription_tier, storage_bytes=1000)
    both = await asyncio.gather(*(_post(client, f.owner, "restore", [p]) for p in gone))
    assert sorted(r.status_code for r in both) == [200, 403]


async def test_an_editors_photo_stays_off_when_the_diarys_owner_is_full(
    client, db_session, f, monkeypatch
):
    """The owner pays for what is on their entries. The editor still gets the photo back."""
    uma_tier = f.uma.subscription_tier
    entry = await make_entry(db_session, f.diary)
    gone = await _photos(db_session, f.uma, 1, entry, size_bytes=600)
    await _post(client, f.uma, "delete", gone)
    await _photos(db_session, f.owner, 1, size_bytes=900)
    _limit(monkeypatch, f.owner.subscription_tier, storage_bytes=1000)
    assert uma_tier != f.owner.subscription_tier or PLAN_LIMITS[uma_tier].storage_bytes >= 600
    said = _said(await _post(client, f.uma, "restore", gone))
    assert (said["restored"], said["left_off"]) == (1, 1)
    assert await _on_entry(db_session, entry) == set()


async def test_uploaded_again_since_there_is_still_one(client, f, s3_client, photos_bucket):
    body = jpeg_with_exif()
    first = await upload_photo(client, auth(f.owner), body)
    await _post(client, f.owner, "delete", [first])
    second = await upload_photo(client, auth(f.owner), body)
    assert first != second
    said = _said(await _post(client, f.owner, "restore", [first]))
    assert said == {"restored": 0, "already_there": 1, "gone": 0, "left_off": 0}
    assert set(await _library(client, f.owner)) == {second}


async def test_two_deleted_copies_come_back_as_one(client, f, s3_client, photos_bucket):
    body, pids = jpeg_with_exif(), []
    for _ in range(2):
        pids.append(await upload_photo(client, auth(f.owner), body))
        await _post(client, f.owner, "delete", pids[-1:])
    said = _said(await _post(client, f.owner, "restore", pids))
    assert (said["restored"], said["already_there"]) == (1, 1)
    assert set(await _library(client, f.owner)) == {pids[1]}  # the newer copy


async def test_erased_for_good_is_gone(client, db_session, f):
    photos = await _photos(db_session, f.owner, 2)
    await _post(client, f.owner, "delete", photos)
    await db_session.delete(photos[0])
    await db_session.commit()
    said = _said(await _post(client, f.owner, "restore", photos))
    assert (said["restored"], said["gone"]) == (1, 1)
    left = select(func.count()).select_from(Photo).where(Photo.deleted_at.is_(None))
    assert await db_session.scalar(left) == 1


async def test_a_diary_of_somebody_elses_is_no_business_of_theirs(client, db_session, f):
    """A photo id of a stranger's diary answers like one that never was."""
    stranger = await make_user(db_session)
    await make_diary(db_session, stranger)
    theirs = await _photos(db_session, stranger)
    await _post(client, stranger, "delete", theirs)
    never = [uuid.uuid4()]
    assert _said(await _post(client, f.owner, "restore", theirs)) == _said(
        await _post(client, f.owner, "restore", never)
    )


# --- Which entries to add them to ----------------------------------------------------------


async def _places(client, who, near: str | None = None, words: str = "") -> dict:
    r = await client.post(
        "/v1/photo-entries", json={"near": near, "words": words}, headers=auth(who)
    )
    assert r.status_code == 200, r.text
    return r.json()


async def test_the_nearest_entries_come_first(client, db_session, f):
    trip = await make_entry(db_session, f.diary, date(2026, 12, 1), "Trip")
    trip.entry_end_date = date(2026, 12, 13)
    for day, title in ((14, "Zoo"), (20, "Snow")):
        await make_entry(db_session, f.diary, date(2026, 12, day), title)
    gone = await make_entry(db_session, f.diary, date(2026, 12, 14), "Thrown out")
    gone.deleted_at = datetime.now(UTC)
    await db_session.commit()
    seen = await _places(client, f.owner, "2026-12-14")
    assert [e["title"] for e in seen["entries"]][:3] == ["Zoo", "Trip", "Snow"]
    assert "Thrown out" not in [e["title"] for e in seen["entries"]]
    assert seen["entries"][0]["diary_name"] == f.diary.name
    assert [d["id"] for d in seen["diaries"]] == [str(f.diary.id)]
    found = await _places(client, f.owner, "2026-12-14", "SNOW")
    assert [e["title"] for e in found["entries"]] == ["Snow"]


async def test_only_diaries_they_can_add_to(client, db_session, f, monkeypatch):
    await make_entry(db_session, f.diary, status="published")
    await db_session.commit()
    assert (await _places(client, f.uma))["entries"]
    assert await _places(client, f.mary) == {"entries": [], "diaries": []}
    _limit(monkeypatch, f.owner.subscription_tier, diaries=0)  # over the plan: read-only
    assert await _places(client, f.owner) == {"entries": [], "diaries": []}


async def test_a_full_entry_says_so(client, db_session, f, monkeypatch):
    _limit(monkeypatch, f.owner.subscription_tier, photos_per_entry=2)
    entry = await make_entry(db_session, f.diary, date(2026, 12, 14))
    first, _ = await _photos(db_session, f.owner, 2, entry)
    assert (await _places(client, f.owner, "2026-12-14"))["entries"][0]["room"] == 0
    await _post(client, f.owner, "delete", [first])
    assert (await _places(client, f.owner, "2026-12-14"))["entries"][0]["room"] == 1


# --- Sending from the library --------------------------------------------------------------


@pytest.fixture
async def friends(db_session, f, monkeypatch) -> list[uuid.UUID]:
    """Eve, who is in no diary here, is a friend of Sam's and Uma's. What is queued to copy."""
    queued: list[uuid.UUID] = []
    monkeypatch.setattr("app.services.photo_shares.queue_shared_photo", queued.append)
    for one in (f.owner, f.uma):
        await make_friends(db_session, one.id, f.eve.id)
    await db_session.commit()
    return queued


async def _send(client, who, photos, to):
    body = {"photo_ids": _ids(photos), "friend_id": str(to.id)}
    return await client.post("/v1/photos/send", json=body, headers=auth(who))


async def test_sent_from_the_library(client, db_session, f, friends):
    photos = await _photos(db_session, f.owner, 2)
    assert _said(await _send(client, f.owner, photos, f.eve)) == {"sent": 2, "already": 0}
    box = (await client.get("/v1/received-photos", headers=auth(f.eve))).json()
    assert [(p["from_name"], p["status"]) for p in box] == [("Sam", "processing")] * 2
    assert len(friends) == 2
    (line,) = await _bell(client, f.eve)
    assert (line["kind"], line["names"], line["photos"]) == ("photos", ["Sam"], 2)


async def test_one_they_have_is_not_sent_twice(client, db_session, f, friends):
    first, second = await _photos(db_session, f.owner, 2)
    await _send(client, f.owner, [first], f.eve)
    again = _said(await _send(client, f.owner, [first, second], f.eve))
    assert again == {"sent": 1, "already": 1}
    assert _said(await _send(client, f.owner, [first], f.eve)) == {"sent": 0, "already": 1}
    assert len(friends) == 2


async def test_only_their_own_photos_and_only_to_a_friend(client, db_session, f, friends):
    mine, deleted = await _photos(db_session, f.owner, 2)
    theirs = await _photos(db_session, f.uma)
    await _post(client, f.owner, "delete", [deleted])
    for photo in (theirs[0], deleted, uuid.uuid4()):
        r = await _send(client, f.owner, [mine, photo], f.eve)
        assert (r.status_code, r.json()["error"]["message"]) == (404, "not_found")
    r = await _send(client, f.owner, [mine], f.mary)
    assert (r.status_code, r.json()["error"]["message"]) == (404, "not_a_friend")
    assert friends == []


async def test_twenty_at_a_time_and_none_twice(client, db_session, f, friends):
    (photo,) = await _photos(db_session, f.owner)
    for photos in ([], [photo, photo], [uuid.uuid4() for _ in range(21)]):
        assert (await _send(client, f.owner, photos, f.eve)).status_code == 422


async def test_no_room_at_the_friends_sends_nothing(client, db_session, f, friends, monkeypatch):
    photos = await _photos(db_session, f.owner, 2, size_bytes=600)
    _limit(monkeypatch, f.eve.subscription_tier, storage_bytes=1000)
    r = await _send(client, f.owner, photos, f.eve)
    assert (r.status_code, r.json()["error"]["message"]) == (409, "friend_box_full")
    assert (await client.get("/v1/received-photos", headers=auth(f.eve))).json() == []


async def test_the_diarys_owner_is_not_told_of_an_editors_own_photo(
    client, db_session, f, friends
):
    """Andrew, 2026-12-29: it is the editor's own upload, also when it is on an entry."""
    entry = await make_entry(db_session, f.diary, status="published")
    photos = await _photos(db_session, f.uma, 1, entry)
    before = await _bell(client, f.owner)
    assert (await _send(client, f.uma, photos, f.eve)).status_code == 200
    assert await _bell(client, f.owner) == before


async def test_a_sent_library_photo_goes_with_the_sender_and_not_with_a_diary(
    client, db_session, f, friends
):
    """The friend's copy stays. What we remember of the sending goes with the sender."""
    from app.workers.hard_delete import hard_delete_diary, hard_delete_user_now

    photos = await _photos(db_session, f.uma)
    await _send(client, f.uma, photos, f.eve)
    count = select(func.count()).select_from(PhotoShare)
    await hard_delete_diary(f.diary.id, even_if_not_due=True)
    assert await db_session.scalar(count) == 1
    await mark_due_for_hard_delete(db_session, f.uma)
    await hard_delete_user_now(f.uma.id)
    assert await db_session.scalar(count) == 0
    assert await db_session.scalar(select(func.count()).select_from(ReceivedPhoto)) == 1


# --- From the review ------------------------------------------------------------------------


async def test_one_whose_30_days_are_over_is_gone(client, db_session, f):
    """The nightly job may have erased some of its files already, and failed on the rest."""
    over, not_yet = await _photos(db_session, f.owner, 2)
    await _post(client, f.owner, "delete", [over, not_yet])
    long_ago = datetime.now(UTC) - timedelta(days=100)
    await db_session.merge(AdminStatus(key=SINCE_KEY, value={"since": long_ago.isoformat()}))
    await db_session.execute(
        update(Photo)
        .where(Photo.id == over.id)
        .values(deleted_at=datetime.now(UTC) - timedelta(days=30, minutes=1))
    )
    await db_session.commit()
    assert [p["id"] for p in await _deleted(client, f.owner)] == _ids([not_yet])
    said = _said(await _post(client, f.owner, "restore", [over, not_yet]))
    assert (said["restored"], said["gone"]) == (1, 1)
    assert set(await _library(client, f.owner)) == {str(not_yet.id)}


async def test_a_full_entry_in_the_trash_does_not_come_back_too_full(
    client, db_session, f, monkeypatch
):
    _limit(monkeypatch, f.owner.subscription_tier, photos_per_entry=1)
    entry = await make_entry(db_session, f.diary)
    (old,) = await _photos(db_session, f.owner, 1, entry)
    await _post(client, f.owner, "delete", [old])
    (new,) = await _photos(db_session, f.owner, 1, entry)
    await client.delete(f"/v1/entries/{entry.id}", headers=auth(f.owner))
    assert _said(await _post(client, f.owner, "restore", [old]))["left_off"] == 1
    r = await client.post(f"/v1/entries/{entry.id}/restore", headers=auth(f.owner))
    assert [p["id"] for p in r.json()["photos"]] == _ids([new])


async def test_a_deleted_photo_keeps_its_30_days_when_its_diary_is_erased(
    client, db_session, f, s3_client, photos_bucket
):
    """Uma was told "Erased in 30 days". The photos still on the diary's entries go with it."""
    from app.workers.hard_delete import hard_delete_diary

    entry = await make_entry(db_session, f.diary)
    deleted, on_it = [
        await upload_photo(client, auth(f.uma), jpeg_with_exif(taken=f"2025:08:1{n} 10:00:00"))
        for n in (1, 2)
    ]
    for pid in (deleted, on_it):
        db_session.add(EntryPhoto(entry_id=entry.id, photo_id=uuid.UUID(pid)))
    await db_session.commit()
    await _post(client, f.uma, "delete", [deleted])
    await hard_delete_diary(f.diary.id, even_if_not_due=True)
    assert [p["id"] for p in await _deleted(client, f.uma)] == [deleted]
    assert _said(await _post(client, f.uma, "restore", [deleted]))["restored"] == 1
    r = await client.get(f"/v1/photos/{deleted}?kind=original", headers=auth(f.uma))
    assert r.status_code == 200
    assert set(await _library(client, f.uma)) == {deleted}
