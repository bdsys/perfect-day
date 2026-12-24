"""The photo inbox (row 126): guests' photos and photos other parents sent, in one list.

What must never happen here: a viewer or a stranger learning that a guest photo exists,
one account's photos or counts reaching another, and the count and the list disagreeing.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, event, update

from app.models import Diary, DiaryPermission, GuestPhoto, ReceivedPhoto
from tests.integration.party_helpers import _member
from tests.integration.photo_share_helpers import copy_now, received_photo
from tests.integration.sharing_helpers import accept, invite, register, set_name, set_tier
from tests.integration.test_public_guest_photos import (
    _live_party,
    _live_request,
    _process,
    _sender,
    _sql,
    _upload,
)


@pytest.fixture(autouse=True)
def no_queues(monkeypatch):
    """The workers' bodies are run by hand."""
    monkeypatch.setattr("app.workers.guest_photos.queue_guest_photo", lambda _gid: None)
    monkeypatch.setattr("app.services.photo_shares.queue_shared_photo", lambda _rid: None)
    monkeypatch.setattr("app.workers.tasks.queue_location_refresh", lambda _eid: None)


async def _guest_photo(client, token, name="Aunt Jo", *, ready=True) -> str:
    gid = (await _upload(client, token, await _sender(client, token, name))).json()["id"]
    if ready:
        await _process(gid)
    return gid


async def _sent_photo(client, db, email, *, ready=True) -> tuple[str, dict]:
    """A photo Sam sent to a new account *email*: (its id in the inbox, the account's headers)."""
    row, headers, _ = await received_photo(client, db, email)
    rid = row.id
    if ready:
        await copy_now(rid)
    return str(rid), headers


async def _inbox(client, headers, diary_id=None, expect=200) -> dict:
    params = {"diary_id": str(diary_id)} if diary_id else {}
    r = await client.get("/v1/photo-inbox", params=params, headers=headers)
    assert r.status_code == expect, r.text
    return r.json()


async def _ids(client, headers, diary_id=None) -> list[str]:
    return [p["id"] for p in (await _inbox(client, headers, diary_id))["photos"]]


async def _count(client, headers) -> int:
    r = await client.get("/v1/feed/summary", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["waiting_photos"]


async def _parent_with_both(client, db, email) -> tuple[dict, str, str, str]:
    """An account with one sent photo and a diary with one guest photo:
    (headers, diary id, guest photo id, sent photo id)."""
    rid, headers = await _sent_photo(client, db, email)
    await set_tier(email, "family")
    await set_name(email, "Mum")
    r = await client.post("/v1/diaries", json={"name": "Emma", "timezone": "UTC"}, headers=headers)
    did = r.json()["id"]
    _, _, token = await _live_request(client, email, "2026-12-01", owner=headers, did=did)
    return headers, did, await _guest_photo(client, token), rid


# ---------------------------------------------------------------------------
# One list, one count
# ---------------------------------------------------------------------------


async def test_both_kinds_are_in_one_list_with_sender_and_diary(client, db_session):
    headers, did, gid, rid = await _parent_with_both(client, db_session, "pi-both@example.com")
    out = await _inbox(client, headers)
    # Newest first, whatever the kind: the guest's came later.
    assert [(p["kind"], p["id"]) for p in out["photos"]] == [("guest", gid), ("sent", rid)]
    guest, sent = out["photos"]
    assert (guest["sender_name"], guest["diary_id"]) == ("Aunt Jo", did)
    assert (guest["source_kind"], guest["source_day"]) == ("photo_request", "2026-12-01")
    gone_on = datetime.fromisoformat(guest["created_at"]) + timedelta(days=30)
    assert guest["delete_after"] == gone_on.astimezone(UTC).date().isoformat()
    assert (sent["from_name"], sent["status"]) == ("Sam", "ready")
    assert sent["photo_id"] is not None
    assert "diary_id" not in sent and "delete_after" not in sent
    assert out["diaries"] == [
        {"id": did, "name": "Emma", "read_only": False, "plan_name": "Family"}
    ]
    assert out["processing"] == 0
    assert await _count(client, headers) == 2


async def test_newest_first_across_kinds(client, db_session):
    headers, _, gid, rid = await _parent_with_both(client, db_session, "pi-order@example.com")
    await _sql(
        update(ReceivedPhoto)
        .where(ReceivedPhoto.id == uuid.UUID(rid))
        .values(received_at=datetime.now(UTC) + timedelta(minutes=5))
    )
    assert await _ids(client, headers) == [rid, gid]


async def test_filing_each_kind_takes_it_out_of_the_list_and_the_count(client, db_session):
    headers, did, gid, rid = await _parent_with_both(client, db_session, "pi-file@example.com")
    r = await client.post(
        f"/v1/guest-photos/{gid}/add", json={"entry_date": "2026-12-01"}, headers=headers
    )
    assert r.status_code == 201, r.text
    assert await _ids(client, headers) == [rid]
    assert await _count(client, headers) == 1
    r = await client.post(
        f"/v1/received-photos/{rid}/add",
        json={"diary_id": did, "entry_id": r.json()["entry_id"]},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    assert await _inbox(client, headers) == {"photos": [], "processing": 0, "diaries": []}
    assert await _count(client, headers) == 0


async def test_photos_being_prepared_are_not_counted(client, db_session):
    rid, headers = await _sent_photo(client, db_session, "pi-proc@example.com", ready=False)
    owner, _, token = await _live_request(client, "pi-proc-o@example.com")
    await _guest_photo(client, token, ready=False)
    # A sent photo is listed at once, as "Getting ready"; a guest's is a number until then.
    sent = await _inbox(client, headers)
    assert [(p["id"], p["status"]) for p in sent["photos"]] == [(rid, "processing")]
    guest = await _inbox(client, owner)
    assert (guest["photos"], guest["processing"]) == ([], 1)
    assert (await _count(client, headers), await _count(client, owner)) == (0, 0)


async def test_nothing_waiting(client):
    headers = await register(client, "pi-empty@example.com")
    assert await _inbox(client, headers) == {"photos": [], "processing": 0, "diaries": []}
    assert await _count(client, headers) == 0


async def test_signed_out_gets_nothing(client):
    assert (await client.get("/v1/photo-inbox")).status_code == 401


# ---------------------------------------------------------------------------
# Who sees what
# ---------------------------------------------------------------------------


async def test_a_viewer_sees_no_guest_photo_and_no_count(client):
    owner, did, token = await _live_request(client, "pi-view@example.com")
    gid = await _guest_photo(client, token)
    await _guest_photo(client, token, name="Uncle", ready=False)
    viewer = await _member(client, owner, did, "pi-view-v@example.com", "viewer")
    assert await _inbox(client, viewer) == {"photos": [], "processing": 0, "diaries": []}
    assert await _count(client, viewer) == 0
    await _inbox(client, viewer, did, expect=403)
    assert await _ids(client, owner) == [gid]


async def test_an_editor_sees_the_diarys_guest_photos_only(client, db_session):
    owner, did, gid, rid = await _parent_with_both(client, db_session, "pi-edit@example.com")
    editor = await _member(client, owner, did, "pi-edit-e@example.com", "editor")
    # The owner's sent photo is the owner's alone.
    assert await _ids(client, editor) == [gid]
    assert await _count(client, editor) == 1
    assert await _ids(client, owner) == [gid, rid]


async def test_an_editors_sent_photos_are_not_the_owners(client, db_session):
    rid, editor = await _sent_photo(client, db_session, "pi-edsent@example.com")
    owner, did, token = await _live_request(client, "pi-edsent-o@example.com")
    gid = await _guest_photo(client, token)
    created = await invite(client, owner, did, "pi-edsent@example.com", "editor")
    assert (await accept(client, editor, created["token"])).status_code == 200
    assert await _ids(client, editor) == [gid, rid]
    assert await _ids(client, owner) == [gid]
    assert await _count(client, owner) == 1


async def test_an_editor_stops_seeing_them_when_the_owner_leaves_family(client):
    owner, did, token = await _live_request(client, "pi-down@example.com")
    gid = await _guest_photo(client, token)
    editor = await _member(client, owner, did, "pi-down-e@example.com", "editor")
    assert await _ids(client, editor) == [gid]
    await set_tier("pi-down@example.com", "plus")
    assert await _inbox(client, editor) == {"photos": [], "processing": 0, "diaries": []}
    assert await _count(client, editor) == 0
    await _inbox(client, editor, did, expect=403)
    assert await _ids(client, owner) == [gid]


async def test_a_stranger_sees_nothing_of_either_kind(client, db_session):
    _, did, _, _ = await _parent_with_both(client, db_session, "pi-str@example.com")
    stranger = await register(client, "pi-str-x@example.com")
    assert await _inbox(client, stranger) == {"photos": [], "processing": 0, "diaries": []}
    assert await _count(client, stranger) == 0
    await _inbox(client, stranger, did, expect=404)


async def test_a_removed_editor_sees_nothing_at_once(client):
    owner, did, token = await _live_request(client, "pi-rm@example.com")
    await _guest_photo(client, token)
    editor = await _member(client, owner, did, "pi-rm-e@example.com", "editor")
    assert await _count(client, editor) == 1
    await _sql(delete(DiaryPermission).where(DiaryPermission.diary_id == uuid.UUID(did)))
    assert await _ids(client, editor) == []
    assert await _count(client, editor) == 0


async def test_a_deleted_diarys_photos_are_gone_from_list_and_count(client):
    owner, did, token = await _live_request(client, "pi-del@example.com")
    await _guest_photo(client, token)
    r = await client.delete(f"/v1/diaries/{did}", headers=owner)
    assert r.status_code in (200, 204), r.text
    assert await _inbox(client, owner) == {"photos": [], "processing": 0, "diaries": []}
    assert await _count(client, owner) == 0
    await _inbox(client, owner, did, expect=404)


# ---------------------------------------------------------------------------
# One diary's photos
# ---------------------------------------------------------------------------


async def test_one_diary_shows_its_guest_photos_only(client, db_session):
    headers, did, gid, _ = await _parent_with_both(client, db_session, "pi-one@example.com")
    r = await client.post("/v1/diaries", json={"name": "Leo", "timezone": "UTC"}, headers=headers)
    did2 = r.json()["id"]
    _, _, token2 = await _live_request(client, "", owner=headers, did=did2)
    gid2 = await _guest_photo(client, token2, name="Uncle")
    out = await _inbox(client, headers, did)
    assert [p["id"] for p in out["photos"]] == [gid]
    assert [d["name"] for d in out["diaries"]] == ["Emma"]
    assert await _ids(client, headers, did2) == [gid2]
    everything = await _inbox(client, headers)
    assert len(everything["photos"]) == 3
    assert [d["name"] for d in everything["diaries"]] == ["Emma", "Leo"]


async def test_one_diary_with_nothing_waiting_still_names_it(client, db_session):
    _, headers = await _sent_photo(client, db_session, "pi-none@example.com")
    r = await client.post("/v1/diaries", json={"name": "Emma", "timezone": "UTC"}, headers=headers)
    out = await _inbox(client, headers, r.json()["id"])
    assert out["photos"] == []
    assert [d["name"] for d in out["diaries"]] == ["Emma"]


async def test_a_read_only_diary_says_so(client):
    owner, did, token = await _live_request(client, "pi-ro@example.com")
    r = await client.post("/v1/diaries", json={"name": "Leo", "timezone": "UTC"}, headers=owner)
    did2 = r.json()["id"]
    _, _, token2 = await _live_request(client, "", owner=owner, did=did2)
    await _guest_photo(client, token)
    await _guest_photo(client, token2)
    await set_tier("pi-ro@example.com", "free")  # keeps the one owned longest
    flags = {d["id"]: d for d in (await _inbox(client, owner))["diaries"]}
    assert (flags[did]["read_only"], flags[did2]["read_only"]) == (False, True)
    assert flags[did2]["plan_name"] == "Free"


async def test_dates_are_in_each_diarys_time_zone(client):
    owner, did, _, token = await _live_party(client, "pi-tz@example.com")
    gid = await _guest_photo(client, token)
    await _sql(update(Diary).where(Diary.id == uuid.UUID(did)).values(timezone="Pacific/Auckland"))
    await _sql(
        update(GuestPhoto)
        .where(GuestPhoto.id == uuid.UUID(gid))
        .values(created_at=datetime(2026, 6, 1, 20, tzinfo=UTC))  # 2 June in Auckland
    )
    photo = (await _inbox(client, owner))["photos"][0]
    assert photo["delete_after"] == "2026-07-02"


# ---------------------------------------------------------------------------
# Cost
# ---------------------------------------------------------------------------


async def test_a_fixed_number_of_queries_however_many_diaries(client, db_session):
    from app.core.database import get_engine

    headers, _, _, _ = await _parent_with_both(client, db_session, "pi-cost@example.com")
    seen: list[str] = []

    def _on(_conn, _cur, statement, *_a):
        seen.append(statement)

    engine = get_engine().sync_engine

    async def cost(path: str) -> int:
        seen.clear()
        event.listen(engine, "before_cursor_execute", _on)
        try:
            assert (await client.get(path, headers=headers)).status_code == 200
        finally:
            event.remove(engine, "before_cursor_execute", _on)
        return len(seen)

    before = (await cost("/v1/photo-inbox"), await cost("/v1/feed/summary"))
    for name in ("Leo", "Mia"):
        r = await client.post(
            "/v1/diaries", json={"name": name, "timezone": "UTC"}, headers=headers
        )
        _, _, token = await _live_request(client, "", owner=headers, did=r.json()["id"])
        await _guest_photo(client, token)
    assert len(await _ids(client, headers)) == 4
    assert (await cost("/v1/photo-inbox"), await cost("/v1/feed/summary")) == before
