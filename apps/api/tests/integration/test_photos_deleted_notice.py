"""The diary's owner hears when somebody else deletes their own photos that were on its entries
(Andrew, 2026-12-30: the photo manager makes that up to 200 at once)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import update

from app.models import Diary, DiaryPermission, Photo
from tests.fixtures.factories import make_diary, make_entry, make_entry_photo
from tests.integration.talk_helpers import auth
from tests.integration.test_bell import _bell
from tests.integration.test_photo_library import _photos, _post, f, refreshed  # noqa: F401


async def _new(client, who) -> int:
    r = await client.get("/v1/feed/summary", headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()["new_notices"]


def _said(line: dict) -> tuple:
    return line["kind"], line["names"], line["photos"], line["entries"], line["entry_title"]


async def test_one_line_for_one_go_and_gone_when_restored(client, db_session, f):  # noqa: F811
    zoo = await make_entry(db_session, f.diary, title="Zoo", status="published")
    photos = await _photos(db_session, f.uma, 3, zoo)
    alone = await _photos(db_session, f.uma)  # on no entry: nobody else's business
    assert (await _post(client, f.uma, "delete", [*photos, *alone])).status_code == 204
    (line,) = await _bell(client, f.owner)
    assert _said(line) == ("photos_deleted", ["Uma"], 3, 1, "Zoo")
    assert (line["entry_id"], line["diary_id"]) == (str(zoo.id), str(f.diary.id))
    assert await _new(client, f.owner) == 1
    for other in (f.uma, f.ana, f.mary):  # not the one who did it, nor who only reads along
        assert [n for n in await _bell(client, other) if n["kind"] == "photos_deleted"] == []

    await _post(client, f.uma, "restore", photos[:1])
    (line,) = await _bell(client, f.owner)
    assert line["photos"] == 2
    await _post(client, f.uma, "restore", photos)
    assert await _bell(client, f.owner) == []
    assert await _new(client, f.owner) == 0


async def test_several_entries_are_one_line_and_each_photo_counts_once(client, db_session, f):  # noqa: F811
    zoo = await make_entry(db_session, f.diary, title="Zoo", status="published")
    beach = await make_entry(db_session, f.diary, title="Beach", status="draft")
    both = await _photos(db_session, f.uma, 2, zoo)
    await make_entry_photo(db_session, entry=beach, photo=both[0])
    await db_session.commit()
    await _post(client, f.uma, "delete", both)
    (line,) = await _bell(client, f.owner)
    assert _said(line) == ("photos_deleted", ["Uma"], 2, 2, None)
    assert (line["entry_id"], line["diary_id"]) == (None, str(f.diary.id))
    assert await _new(client, f.owner) == 1


async def test_a_line_for_each_diary_with_its_own_photos_only(client, db_session, f):  # noqa: F811
    zoo = await make_entry(db_session, f.diary, title="Zoo", status="published")
    hers = await make_diary(db_session, f.uma)
    own = await make_entry(db_session, hers, title="Mine", status="published")
    photos = [*await _photos(db_session, f.uma, 1, zoo), *await _photos(db_session, f.uma, 2, own)]
    await _post(client, f.uma, "delete", photos)
    (line,) = await _bell(client, f.owner)
    assert _said(line) == ("photos_deleted", ["Uma"], 1, 1, "Zoo")
    assert await _bell(client, f.uma) == []


async def test_not_the_owners_own_nor_an_entry_in_the_trash(client, db_session, f):  # noqa: F811
    zoo = await make_entry(db_session, f.diary, status="published")
    trash = await make_entry(db_session, f.diary, status="published")
    trash.deleted_at = datetime.now(UTC)
    await _post(client, f.owner, "delete", await _photos(db_session, f.owner, 2, zoo))
    await _post(client, f.uma, "delete", await _photos(db_session, f.uma, 1, trash))
    assert await _bell(client, f.owner) == []
    assert await _new(client, f.owner) == 0


async def test_restoring_is_only_promised_while_they_can_edit(client, db_session, f):  # noqa: F811
    """Afterwards a restored photo comes back to their library, not to the entry."""
    zoo = await make_entry(db_session, f.diary, status="published")
    await _post(client, f.uma, "delete", await _photos(db_session, f.uma, 1, zoo))
    (line,) = await _bell(client, f.owner)
    assert line["can_come_back"] is True
    await db_session.execute(
        update(DiaryPermission).where(DiaryPermission.user_id == f.uma.id).values(role="viewer")
    )
    await db_session.commit()
    (line,) = await _bell(client, f.owner)
    assert (line["photos"], line["can_come_back"]) == (1, False)


async def test_one_line_a_day_however_many_times_they_delete(client, db_session, f):  # noqa: F811
    zoo = await make_entry(db_session, f.diary, title="Zoo", status="published")
    photos = await _photos(db_session, f.uma, 4, zoo)
    await _post(client, f.uma, "delete", photos)
    noon = datetime.now(UTC).replace(hour=12, minute=0) - timedelta(days=2)
    for photo, when in zip(photos, (0, 1, 3, 30), strict=True):  # hours: the last a day later
        await db_session.execute(
            update(Photo)
            .where(Photo.id == photo.id)
            .values(deleted_at=noon + timedelta(hours=when))
        )
    await db_session.commit()
    later, day = await _bell(client, f.owner)
    assert (later["photos"], day["photos"]) == (1, 3)
    assert datetime.fromisoformat(day["at"]) == noon + timedelta(hours=3)  # the newest dates it
    assert await _new(client, f.owner) == 2


async def test_only_since_they_own_the_diary_and_for_30_days(client, db_session, f):  # noqa: F811
    zoo = await make_entry(db_session, f.diary, status="published")
    (photo,) = await _photos(db_session, f.uma, 1, zoo)
    await _post(client, f.uma, "delete", [photo])
    assert len(await _bell(client, f.owner)) == 1
    now = datetime.now(UTC)
    await db_session.execute(
        update(Photo).where(Photo.id == photo.id).values(deleted_at=now - timedelta(days=31))
    )
    await db_session.commit()
    assert await _bell(client, f.owner) == []
    await db_session.execute(
        update(Photo).where(Photo.id == photo.id).values(deleted_at=now - timedelta(days=2))
    )
    await db_session.execute(
        update(Diary).where(Diary.id == f.diary.id).values(owned_since=now - timedelta(days=1))
    )
    await db_session.commit()
    assert await _bell(client, f.owner) == []
