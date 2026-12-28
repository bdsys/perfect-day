"""Row 121: the Feed endpoints: what is in it, paging, seen, and the summary."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import delete, event

from app.core.security import create_access_token
from app.models import Diary, DiaryPermission, Entry
from tests.fixtures.factories import (
    make_diary,
    make_entry,
    make_entry_photo,
    make_photo,
    make_user,
)


def _auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(str(user.id))}"}


async def _share(db, diary, user, role="viewer") -> None:
    db.add(DiaryPermission(diary_id=diary.id, user_id=user.id, role=role))
    await db.commit()


async def _published(db, diary, ago: timedelta, at: datetime | None = None, **fields) -> Entry:
    e = await make_entry(db, diary, status="published")
    e.published_at = at or datetime.now(UTC) - ago
    for k, v in fields.items():
        setattr(e, k, v)
    await db.commit()
    return e


@pytest.fixture
async def family(client, db_session):
    owner = await make_user(db_session, display_name="Sam", subscription_tier="family")
    member = await make_user(db_session, display_name="Mary")
    diary = await make_diary(db_session, owner, name="Nora's Diary")
    await _share(db_session, diary, member)
    return owner, member, diary


async def test_feed_shows_shared_published_entries_only(client, db_session):
    owner = await make_user(db_session, subscription_tier="family")
    editor = await make_user(db_session)
    shared = await make_diary(db_session, owner, name="Shared")
    own = await make_diary(db_session, editor, name="Own")
    stranger = await make_diary(db_session, owner, name="Not shared")
    await _share(db_session, shared, editor, role="editor")
    hour = timedelta(hours=1)
    shown = await _published(db_session, shared, hour)
    await make_entry(db_session, shared)  # a draft, which an editor may open in the diary
    await _published(db_session, shared, hour, deleted_at=datetime.now(UTC))
    await _published(db_session, own, hour)
    await _published(db_session, stranger, hour)

    body = (await client.get("/v1/feed", headers=_auth(editor))).json()
    assert [e["id"] for e in body["entries"]] == [str(shown.id)]
    assert body["has_shared_diaries"] is True
    assert body["next_cursor"] is None


async def test_feed_needs_sign_in(client):
    for method, path in (
        ("GET", "/v1/feed"),
        ("POST", "/v1/feed/seen"),
        ("GET", "/v1/feed/summary"),
    ):
        assert (await client.request(method, path)).status_code == 401


async def test_feed_order_is_by_publish_time(client, db_session, family):
    _, member, diary = family
    newer_day = await _published(
        db_session, diary, timedelta(hours=2), entry_date=date(2026, 12, 12)
    )
    old_day = await _published(db_session, diary, timedelta(hours=1), entry_date=date(2020, 1, 1))
    body = (await client.get("/v1/feed", headers=_auth(member))).json()
    assert [e["id"] for e in body["entries"]] == [str(old_day.id), str(newer_day.id)]


async def test_feed_pages_without_repeats_or_gaps(client, db_session, family):
    _, member, diary = family
    same = datetime.now(UTC) - timedelta(days=2)
    made = [await _published(db_session, diary, timedelta(hours=n + 1)) for n in range(8)]
    made += [await _published(db_session, diary, timedelta(0), at=same) for _ in range(5)]
    made += [await _published(db_session, diary, timedelta(days=30 + n)) for n in range(12)]
    got: list[str] = []
    cursor, pages = None, 0
    while True:
        params = {"limit": 10, **({"cursor": cursor} if cursor else {})}
        r = await client.get("/v1/feed", params=params, headers=_auth(member))
        assert r.status_code == 200, r.text
        body = r.json()
        # Only the first page says what is new.
        assert (body["new_entry_ids"] is None) is (pages > 0)
        got += [e["id"] for e in body["entries"]]
        pages += 1
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert pages == 3
    assert len(got) == 25
    assert set(got) == {str(e.id) for e in made}


async def test_feed_hides_private_fields(client, db_session, family):
    owner, member, diary = family
    diary.subject_relation = "child"
    diary.birth_date = date(2023, 3, 14)
    e = await _published(
        db_session,
        diary,
        timedelta(hours=1),
        lat=47.606209,
        lon=-122.3,
        location_name="Seattle",
        flagged_tokens=["x"],
    )
    second = await make_photo(db_session, user=owner, lat=47.606209, lon=-122.3)
    first = await make_photo(db_session, user=owner)
    gone = await make_photo(db_session, user=owner)
    gone.deleted_at = datetime.now(UTC)
    await make_entry_photo(db_session, entry=e, photo=second, position=2)
    await make_entry_photo(db_session, entry=e, photo=first, position=1)
    await make_entry_photo(db_session, entry=e, photo=gone, position=0)
    await db_session.commit()

    r = await client.get("/v1/feed", headers=_auth(member))
    entry = r.json()["entries"][0]
    assert set(entry) == {
        "id", "diary_id", "diary_name", "owner", "entry_date", "entry_end_date",
        "title", "body_markdown", "photo_ids", "published_at", "reactions", "comment_count",
        "child_age", "just_us", "tagged", "tagged_names",
    }  # fmt: skip
    assert entry["child_age"]  # the age is for the family; the birth date below is not
    assert entry["owner"] == {
        "id": str(owner.id),
        "name": "Sam",
        "avatar": {"kind": "initial"},
    }
    assert entry["diary_name"] == "Nora's Diary"
    assert entry["photo_ids"] == [str(first.id), str(second.id)]
    assert "@" not in r.text
    assert "-122.3" not in r.text
    assert "47.606209" not in r.text  # in full: "47.6" also matches a time ending in :47.6
    assert "2023-03-14" not in r.text


async def test_removed_member_gets_nothing_on_the_next_page(client, db_session, family):
    _, member, diary = family
    for n in range(3):
        await _published(db_session, diary, timedelta(hours=n + 1))
    first = (await client.get("/v1/feed?limit=2", headers=_auth(member))).json()
    await db_session.execute(delete(DiaryPermission).where(DiaryPermission.user_id == member.id))
    await db_session.commit()
    r = await client.get(
        "/v1/feed", params={"limit": 2, "cursor": first["next_cursor"]}, headers=_auth(member)
    )
    assert r.status_code == 200
    assert r.json()["entries"] == []
    assert r.json()["next_cursor"] is None
    assert r.json()["has_shared_diaries"] is False


@pytest.mark.parametrize(
    "cursor", ["nonsense", "2026-12-18", "x_y", f"_{uuid.UUID(int=1)}", f"2026-12-18_{'z' * 36}"]
)
async def test_bad_cursor_is_400(client, family, cursor):
    _, member, _ = family
    r = await client.get("/v1/feed", params={"cursor": cursor}, headers=_auth(member))
    assert r.status_code == 400
    assert "invalid_cursor" in r.text


async def test_new_ids_on_the_first_page_then_seen_clears(client, db_session, family):
    _, member, diary = family
    new = await _published(db_session, diary, timedelta(hours=1))
    await _published(db_session, diary, timedelta(days=8))
    body = (await client.get("/v1/feed", headers=_auth(member))).json()
    assert body["new_entry_ids"] == [str(new.id)]
    assert len(body["entries"]) == 2
    r = await client.post("/v1/feed/seen", json={"up_to": body["as_of"]}, headers=_auth(member))
    assert r.status_code == 204
    again = (await client.get("/v1/feed", headers=_auth(member))).json()
    assert again["new_entry_ids"] == []
    assert len(again["entries"]) == 2


async def test_entry_published_after_as_of_stays_new(client, db_session, family):
    _, member, diary = family
    as_of = (await client.get("/v1/feed", headers=_auth(member))).json()["as_of"]
    late = await _published(db_session, diary, timedelta(0))
    await client.post("/v1/feed/seen", json={"up_to": as_of}, headers=_auth(member))
    body = (await client.get("/v1/feed", headers=_auth(member))).json()
    assert body["new_entry_ids"] == [str(late.id)]


async def test_seen_in_the_future_counts_as_now(client, db_session, family):
    _, member, diary = family
    far = (datetime.now(UTC) + timedelta(days=365)).isoformat()
    assert (
        await client.post("/v1/feed/seen", json={"up_to": far}, headers=_auth(member))
    ).status_code == 204
    late = await _published(db_session, diary, timedelta(0))
    body = (await client.get("/v1/feed", headers=_auth(member))).json()
    assert body["new_entry_ids"] == [str(late.id)]


async def test_seen_one_diary(client, db_session, family):
    owner, member, diary = family
    other = await make_diary(db_session, owner, name="Other")
    await _share(db_session, other, member)
    await _published(db_session, diary, timedelta(hours=1))
    kept = await _published(db_session, other, timedelta(hours=1))
    path = f"/v1/diaries/{diary.id}/entries/seen"
    assert (await client.post(path, headers=_auth(member))).status_code == 204
    body = (await client.get("/v1/feed", headers=_auth(member))).json()
    assert body["new_entry_ids"] == [str(kept.id)]
    assert (await client.post(path, headers=_auth(owner))).status_code == 204
    outsider = await make_user(db_session)
    assert (await client.post(path, headers=_auth(outsider))).status_code == 404


@pytest.mark.parametrize(
    ("owns", "shared", "home"),
    [
        ("live", False, "/diaries"),
        (None, True, "/feed"),
        ("live", True, "/diaries"),
        (None, False, "/diaries"),
        ("trash", True, "/feed"),
    ],
)
async def test_summary_home(client, db_session, owns, shared, home):
    owner, me = await make_user(db_session), await make_user(db_session)
    own_ids = []
    if owns:
        mine = await make_diary(db_session, me, name="Leo's Diary")
        if owns == "trash":
            (await db_session.get(Diary, mine.id)).deleted_at = datetime.now(UTC)
            await db_session.commit()
        else:
            own_ids = [{"id": str(mine.id), "name": "Leo's Diary"}]
    if shared:
        theirs = await make_diary(db_session, owner)
        await _share(db_session, theirs, me)
        await _published(db_session, theirs, timedelta(hours=1))
    body = (await client.get("/v1/feed/summary", headers=_auth(me))).json()
    assert body == {
        "new_entries": 1 if shared else 0,
        "new_photo_entries": 0,
        "new_notices": 0,
        "waiting_photos": 0,
        "home": home,
        "own_diaries": own_ids,
    }


async def test_a_shared_diary_in_the_trash_does_not_make_the_feed_home(
    client, db_session, family
):
    _, member, diary = family
    (await db_session.get(Diary, diary.id)).deleted_at = datetime.now(UTC)
    await db_session.commit()
    body = (await client.get("/v1/feed/summary", headers=_auth(member))).json()
    assert body["home"] == "/diaries"
    feed = (await client.get("/v1/feed", headers=_auth(member))).json()
    assert feed["has_shared_diaries"] is False


async def test_feed_query_count_does_not_grow(client, db_session):
    import app.core.database as db_module

    counts = []
    for n in (1, 4):
        owner, member = await make_user(db_session), await make_user(db_session)
        for i in range(n):
            d = await make_diary(db_session, owner, name=f"D{i}")
            await _share(db_session, d, member)
            for h in range(2):
                e = await _published(db_session, d, timedelta(hours=h + 1))
                p = await make_photo(db_session, user=owner)
                await make_entry_photo(db_session, entry=e, photo=p)
        await db_session.commit()
        seen: list[str] = []

        def count(conn, cur, statement, *args, seen=seen):
            seen.append(statement)

        engine = db_module._engine.sync_engine
        event.listen(engine, "before_cursor_execute", count)
        try:
            r = await client.get("/v1/feed", headers=_auth(member))
        finally:
            event.remove(engine, "before_cursor_execute", count)
        assert len(r.json()["entries"]) == 2 * n
        counts.append(len(seen))
    assert counts[0] == counts[1]


async def test_diary_list_has_owner_and_new_entries_for_members_only(client, db_session, family):
    owner, member, diary = family
    await _published(db_session, diary, timedelta(hours=1))
    for path in ("/v1/diaries", f"/v1/diaries/{diary.id}"):
        theirs = (await client.get(path, headers=_auth(member))).json()
        mine = (await client.get(path, headers=_auth(owner))).json()
        if isinstance(theirs, list):
            theirs, mine = theirs[0], mine[0]
        assert theirs["owner"] == {
            "id": str(owner.id),
            "name": "Sam",
            "avatar": {"kind": "initial"},
        }
        assert theirs["new_entries"] == 1
        assert mine["owner"] is None
        assert mine["new_entries"] is None
