"""The parent's side of guest photos: the review queue, adding to entries, deleting, the
banner data and the 30-day sweep.

What must never happen here: a photo added to a diary keeping its location or camera, a
refused add losing the waiting photo, any path leaving an object under `guest/{diary}/`
(Review Focus 4), and a viewer seeing or acting on photos.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from io import BytesIO
from zoneinfo import ZoneInfo

import pytest
from PIL import Image
from sqlalchemy import event, update

from app.core.photo_crypto import PURPOSE_FULL, decrypt_stream, unwrap_dek
from app.models import Diary, EntryPhoto, GuestPhoto, GuestPhotoSender, Photo
from tests.integration.party_helpers import _member, _new_party, _publish, _token_of
from tests.integration.photo_helpers import jpeg_with_exif
from tests.integration.sharing_helpers import set_tier
from tests.integration.test_public_guest_photos import (
    _jpeg,
    _live_party,
    _live_request,
    _process,
    _rows,
    _sender,
    _sql,
    _upload,
)

NOW = "app.routers.v1.guest_photos._now"


@pytest.fixture(autouse=True)
def queued(monkeypatch):
    ids: list[uuid.UUID] = []
    monkeypatch.setattr(
        "app.workers.guest_photos.queue_guest_photo", lambda gid: ids.append(uuid.UUID(str(gid)))
    )
    return ids


@pytest.fixture(autouse=True)
def no_location_queue(monkeypatch):
    monkeypatch.setattr("app.workers.tasks.queue_location_refresh", lambda _eid: None)


@pytest.fixture
def objects(s3_client, photos_bucket):
    def _list(did: str) -> list[str]:
        resp = s3_client.list_objects_v2(Bucket=photos_bucket, Prefix=f"guest/{did}/")
        return sorted(o["Key"] for o in resp.get("Contents", []))

    return _list


async def _ready(client, token, did, *, name="Gran", body=None) -> str:
    """A guest photo that has been sent and re-encoded, ready for review."""
    secret = await _sender(client, token, name)
    gid = (await _upload(client, token, secret, body=body)).json()["id"]
    await _process(gid)
    return gid


async def _entry(client, owner, did, day="2026-12-14") -> str:
    r = await client.post(f"/v1/diaries/{did}/entries", json={"entry_date": day}, headers=owner)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _queue(client, owner, did, expect=200) -> dict:
    r = await client.get(f"/v1/diaries/{did}/guest-photos", headers=owner)
    assert r.status_code == expect, r.text
    return r.json()


async def _add(client, owner, gid, expect=201, **body):
    r = await client.post(f"/v1/guest-photos/{gid}/add", json=body, headers=owner)
    assert r.status_code == expect, r.text
    return r


async def _get(model, pk):
    from app.core.database import get_session_factory

    async with get_session_factory()() as s:
        return await s.get(model, uuid.UUID(str(pk)))


# ---------------------------------------------------------------------------
# Listing
# ---------------------------------------------------------------------------


async def test_manager_lists_ready_photos_with_source(client):
    owner, did, req_token = await _live_request(client, "gr-list@example.com", "2026-12-01")
    party = await _new_party(
        client,
        owner,
        did,
        party_date=datetime.now(tz=UTC).date().isoformat(),
        start_time="00:00:00",
    )
    await _publish(client, owner, party["id"])
    party_token = await _token_of(client, owner, party["id"])
    g_req = await _ready(client, req_token, did, name="Aunt")
    g_party = await _ready(client, party_token, did, name="Uncle")
    # A third, still processing and a fourth failed: neither is listed.
    secret = await _sender(client, party_token, "Cousin")
    await _upload(client, party_token, secret)
    await _upload(client, party_token, secret, body=b"not a picture at all" * 4, expect=415)

    out = await _queue(client, owner, did)
    assert out["processing"] == 1
    by_id = {p["id"]: p for p in out["photos"]}
    assert set(by_id) == {g_req, g_party}
    assert set(by_id[g_req]) == {
        "id", "sender_name", "source_kind", "source_title", "source_day", "taken_at",
        "suggested_date", "created_at", "delete_after",
    }  # fmt: skip
    r = by_id[g_req]
    assert (r["sender_name"], r["source_kind"], r["source_title"], r["source_day"]) == (
        "Aunt", "photo_request", None, "2026-12-01",
    )  # fmt: skip
    assert r["suggested_date"] == "2026-12-01"
    p = by_id[g_party]
    assert (p["sender_name"], p["source_kind"], p["source_title"], p["source_day"]) == (
        "Uncle", "party", "Emma's 6th birthday", None,
    )  # fmt: skip
    assert p["suggested_date"] == party["party_date"]

    # Deleting the invitation keeps the photo, and the title goes (call 6).
    assert (await client.delete(f"/v1/parties/{party['id']}", headers=owner)).status_code == 204
    out = await _queue(client, owner, did)
    gone = next(x for x in out["photos"] if x["id"] == g_party)
    assert (gone["source_kind"], gone["source_title"], gone["sender_name"]) == (
        "party", None, "Uncle",
    )  # fmt: skip


async def test_newest_first(client):
    owner, did, token = await _live_request(client, "gr-order@example.com")
    first = await _ready(client, token, did, name="One")
    second = await _ready(client, token, did, name="Two")
    assert [p["id"] for p in (await _queue(client, owner, did))["photos"]] == [second, first]


async def test_viewer_403(client):
    owner, did, token = await _live_request(client, "gr-view@example.com")
    gid = await _ready(client, token, did)
    viewer = await _member(client, owner, did, "gr-view-v@example.com", "viewer")
    assert (await client.get(f"/v1/diaries/{did}/guest-photos", headers=viewer)).status_code == 403
    for method, url, kw in [
        ("get", f"/v1/guest-photos/{gid}/image?kind=thumb", {}),
        ("post", f"/v1/guest-photos/{gid}/add", {"json": {"entry_date": "2026-12-14"}}),
        ("delete", f"/v1/guest-photos/{gid}", {}),
    ]:
        r = await getattr(client, method)(url, headers=viewer, **kw)
        assert r.status_code == 403, (method, r.text)
    assert (await _get(GuestPhoto, gid)).status == "ready"


async def test_stranger_gets_404(client):
    from tests.integration.sharing_helpers import register

    _, did, token = await _live_request(client, "gr-404@example.com")
    gid = await _ready(client, token, did)
    other = await register(client, "gr-404-o@example.com")
    assert (await client.get(f"/v1/diaries/{did}/guest-photos", headers=other)).status_code == 404
    assert (await client.delete(f"/v1/guest-photos/{gid}", headers=other)).status_code == 404
    assert (
        await client.delete(f"/v1/guest-photos/{uuid.uuid4()}", headers=other)
    ).status_code == 404


async def test_editor_can_review_on_family(client):
    owner, did, token = await _live_request(client, "gr-edit@example.com")
    gid = await _ready(client, token, did)
    editor = await _member(client, owner, did, "gr-edit-e@example.com", "editor")
    assert [p["id"] for p in (await _queue(client, editor, did))["photos"]] == [gid]


async def test_suggested_date_prefers_taken_at_in_diary_tz(client):
    owner, did, token = await _live_request(client, "gr-sugg@example.com", "2026-12-01")
    await _sql(update(Diary).where(Diary.id == uuid.UUID(did)).values(timezone="Pacific/Auckland"))
    # 20:00 UTC on 14 Aug is 08:00 on the 15th in Auckland.
    body = jpeg_with_exif("2025:08:14 20:00:00", offset="+00:00")
    gid = await _ready(client, token, did, body=body)
    photo = (await _queue(client, owner, did))["photos"][0]
    assert photo["id"] == gid
    assert photo["suggested_date"] == "2025-08-15"
    assert photo["taken_at"] is not None


@pytest.mark.parametrize("taken", ["2025:08:14 06:30:00", "2025:08:14 20:00:00"])
async def test_a_time_without_a_zone_is_the_diarys(client, taken):
    owner, did, token = await _live_request(client, "gr-zone@example.com", "2026-12-01")
    zone = "America/Los_Angeles"
    await _sql(update(Diary).where(Diary.id == uuid.UUID(did)).values(timezone=zone))
    gid = await _ready(client, token, did, body=jpeg_with_exif(taken))

    assert (await _queue(client, owner, did))["photos"][0]["suggested_date"] == "2025-08-14"
    # The diary's own copy has no EXIF left: it keeps the time.
    entry_id = await _entry(client, owner, did)
    pid = (await _add(client, owner, gid, entry_id=entry_id)).json()["photo_id"]
    hour = int(taken[11:13])
    expected = datetime(2025, 8, 14, hour, int(taken[14:16]), tzinfo=ZoneInfo(zone))
    assert (await _get(Photo, pid)).taken_at == expected


async def test_suggested_date_falls_back_to_upload_day_in_diary_tz(client):
    owner, did, token = await _live_request(client, "gr-sugg2@example.com")
    gid = await _ready(client, token, did)
    await _sql(update(Diary).where(Diary.id == uuid.UUID(did)).values(timezone="Pacific/Auckland"))
    created = (await _get(GuestPhoto, gid)).created_at
    # A request's own day wins over the upload day, so drop the link to the request.
    await _sql(update(GuestPhotoSender).values(photo_request_id=None))
    expected = created.astimezone(__import__("zoneinfo").ZoneInfo("Pacific/Auckland")).date()
    assert (await _queue(client, owner, did))["photos"][0]["suggested_date"] == expected.isoformat()


async def test_delete_after_is_upload_plus_30(client):
    owner, did, token = await _live_request(client, "gr-after@example.com")
    gid = await _ready(client, token, did)
    await _sql(update(Diary).where(Diary.id == uuid.UUID(did)).values(timezone="Pacific/Auckland"))
    at = datetime(2026, 11, 20, 23, 30, tzinfo=UTC)  # 12:30 on the 21st in Auckland
    await _sql(update(GuestPhoto).where(GuestPhoto.id == uuid.UUID(gid)).values(created_at=at))
    photo = (await _queue(client, owner, did))["photos"][0]
    assert photo["delete_after"] == "2026-12-21"


def test_delete_after_is_the_day_the_sweep_deletes_across_a_dst_change():
    """The sweep deletes 30 x 24 hours after the upload. Across a clock change that
    instant can fall on the day before "upload's local date + 30"; the date shown on the
    card and the banner must be the day it really goes."""
    from zoneinfo import ZoneInfo

    from app.services.guest_photos import DELETE_AFTER_DAYS, delete_after

    tz = "America/Los_Angeles"
    created = datetime(2026, 10, 3, 7, 30, tzinfo=UTC)  # 00:30 PDT on 3 Oct
    assert created.astimezone(ZoneInfo(tz)).date().isoformat() == "2026-10-03"
    swept = created + timedelta(days=DELETE_AFTER_DAYS)  # clocks went back on 1 Nov
    assert swept.astimezone(ZoneInfo(tz)).isoformat() == "2026-11-01T23:30:00-08:00"
    assert delete_after(created, tz).isoformat() == "2026-11-01"
    # The same instant given in local time gives the same day.
    assert delete_after(created.astimezone(ZoneInfo(tz)), tz).isoformat() == "2026-11-01"


async def test_image_decrypts_to_clean_jpeg(client):
    owner, did, token = await _live_request(client, "gr-img@example.com")
    gid = await _ready(client, token, did)
    for kind in ("thumb", "full"):
        r = await client.get(f"/v1/guest-photos/{gid}/image?kind={kind}", headers=owner)
        assert r.status_code == 200
        assert r.headers["content-type"] == "image/jpeg"
        assert Image.open(BytesIO(r.content)).format == "JPEG"
    assert (
        await client.get(f"/v1/guest-photos/{gid}/image?kind=x", headers=owner)
    ).status_code == 422


async def test_image_404_unless_ready(client, queued):
    owner, did, token = await _live_request(client, "gr-img2@example.com")
    secret = await _sender(client, token)
    gid = (await _upload(client, token, secret)).json()["id"]  # still processing
    assert (await client.get(f"/v1/guest-photos/{gid}/image", headers=owner)).status_code == 404


# ---------------------------------------------------------------------------
# Adding
# ---------------------------------------------------------------------------


async def test_add_to_existing_entry(client, objects):
    owner, did, token = await _live_request(client, "gr-add@example.com")
    gid = await _ready(client, token, did, body=jpeg_with_exif())
    eid = await _entry(client, owner, did)
    assert len(objects(did)) == 2

    r = await _add(client, owner, gid, entry_id=eid)
    body = r.json()
    assert body["entry_id"] == eid

    photo = await _get(Photo, body["photo_id"])
    diary = await _get(Diary, did)
    assert photo.source == "guest"
    assert photo.user_id == diary.owner_user_id
    assert photo.lat is None and photo.lon is None
    gp = await _get(GuestPhoto, gid)
    assert gp.status == "added" and gp.photo_id == photo.id and gp.added_at is not None
    assert (gp.s3_key, gp.thumbnail_s3_key, gp.upload_s3_key) == (None, None, None)
    assert objects(did) == []
    links = await _rows(EntryPhoto, EntryPhoto.entry_id == uuid.UUID(eid))
    assert [str(link.photo_id) for link in links] == [body["photo_id"]]
    # The diary photo is the re-encoded copy: a clean JPEG with no metadata.
    from app.services.photos import get_object_bytes

    dek = unwrap_dek(photo.dek_ciphertext, photo.user_id)
    jpeg = decrypt_stream(get_object_bytes(photo.s3_key), dek, PURPOSE_FULL)
    assert len(Image.open(BytesIO(jpeg)).getexif()) == 0
    # It is no longer in the queue.
    assert (await _queue(client, owner, did))["photos"] == []


async def test_editor_adds_photo_owned_by_diary_owner(client):
    owner, did, token = await _live_request(client, "gr-addeditor@example.com")
    gid = await _ready(client, token, did)
    editor = await _member(client, owner, did, "gr-addeditor-e@example.com", "editor")
    eid = await _entry(client, editor, did)
    r = await _add(client, editor, gid, entry_id=eid)
    photo = await _get(Photo, r.json()["photo_id"])
    owner_id = (await _get(Diary, did)).owner_user_id
    assert photo.user_id == owner_id
    # The editor put it there, so it is news to the others and not to them.
    (link,) = await _rows(EntryPhoto, EntryPhoto.photo_id == photo.id)
    me = (await client.get("/v1/auth/me", headers=editor)).json()
    assert str(link.added_by_user_id) == me["id"]
    assert link.added_at is not None


async def test_add_to_new_entry_date(client, monkeypatch):
    queued_entries: list = []
    monkeypatch.setattr("app.workers.tasks.queue_location_refresh", queued_entries.append)
    owner, did, token = await _live_request(client, "gr-new@example.com")
    gid = await _ready(client, token, did)
    r = await _add(client, owner, gid, entry_date="2026-11-30")
    from app.models import Entry

    entry = await _get(Entry, r.json()["entry_id"])
    assert (entry.entry_date.isoformat(), entry.status, entry.created_by) == (
        "2026-11-30", "draft", "manual",
    )  # fmt: skip
    assert entry.diary_id == uuid.UUID(did)
    assert queued_entries == [entry.id]
    links = await _rows(EntryPhoto, EntryPhoto.entry_id == entry.id)
    assert len(links) == 1


@pytest.mark.parametrize("body", [{}, {"entry_id": str(uuid.uuid4()), "entry_date": "2026-11-30"}])
async def test_add_needs_exactly_one_target(client, body):
    owner, did, token = await _live_request(client, f"gr-one-{len(body)}@example.com")
    gid = await _ready(client, token, did)
    await _add(client, owner, gid, expect=422, **body)
    assert (await _get(GuestPhoto, gid)).status == "ready"


async def test_add_to_entry_of_another_diary_404(client):
    owner, did, token = await _live_request(client, "gr-other@example.com")
    gid = await _ready(client, token, did)
    r = await client.post("/v1/diaries", json={"name": "Two", "timezone": "UTC"}, headers=owner)
    other_entry = await _entry(client, owner, r.json()["id"])
    await _add(client, owner, gid, expect=404, entry_id=other_entry)
    await _add(client, owner, gid, expect=404, entry_id=str(uuid.uuid4()))
    assert (await _get(GuestPhoto, gid)).status == "ready"


async def test_add_respects_free_photo_limit(client, objects):
    from tests.integration.party_helpers import _owner
    from tests.integration.photo_helpers import upload_photo

    owner, did = await _owner(client, "gr-free@example.com", "free")
    await set_tier("gr-free@example.com", "family")
    r = await client.post(
        f"/v1/diaries/{did}/photo-requests", json={"day": "2026-12-01"}, headers=owner
    )
    token = r.json()["link"]["token"]
    gid = await _ready(client, token, did)
    eid = await _entry(client, owner, did)
    photo_id = await upload_photo(client, owner, _jpeg())
    r = await client.post(f"/v1/entries/{eid}/photos", json={"photo_id": photo_id}, headers=owner)
    assert r.status_code in (200, 201), r.text
    await set_tier("gr-free@example.com", "free")

    r = await _add(client, owner, gid, expect=403, entry_id=eid)
    assert r.json()["detail"]["details"]["source"] == "photo"
    assert (await _get(GuestPhoto, gid)).status == "ready"
    assert len(objects(did)) == 2  # the waiting photo is untouched
    # A new entry on Free has room for the first photo.
    await _add(client, owner, gid, entry_date="2026-12-02")


async def test_add_blocked_on_read_only_diary(client):
    from tests.integration.party_helpers import _owner

    owner, did = await _owner(client, "gr-ro@example.com", "plus")
    r = await client.post("/v1/diaries", json={"name": "Two", "timezone": "UTC"}, headers=owner)
    newer = r.json()["id"]
    r = await client.post(
        f"/v1/diaries/{newer}/photo-requests", json={"day": "2026-12-01"}, headers=owner
    )
    token = r.json()["link"]["token"]
    gid = await _ready(client, token, newer)
    await set_tier("gr-ro@example.com", "free")  # the newer diary is now read-only
    r = await _add(client, owner, gid, expect=403, entry_date="2026-12-02")
    assert r.json()["detail"]["details"]["source"] == "diary_read_only"
    # Viewing and deleting still work.
    assert len((await _queue(client, owner, newer))["photos"]) == 1
    assert (await client.delete(f"/v1/guest-photos/{gid}", headers=owner)).status_code == 204


@pytest.mark.parametrize("status", ["processing", "failed", "added"])
async def test_add_not_ready_409(client, status):
    owner, did, token = await _live_request(client, f"gr-nr-{status}@example.com")
    gid = await _ready(client, token, did)
    await _sql(update(GuestPhoto).where(GuestPhoto.id == uuid.UUID(gid)).values(status=status))
    r = await _add(client, owner, gid, expect=409, entry_date="2026-12-02")
    assert r.json()["error"]["message"] == "not_ready"


async def test_add_storage_error_after_commit_keeps_the_add(client, monkeypatch, objects):
    """The photo is in the diary once committed; a failing delete is logged and the
    30-day sweep finishes the cleanup."""
    owner, did, token = await _live_request(client, "gr-stor@example.com")
    gid = await _ready(client, token, did)

    def boom(_gp):
        raise OSError("storage down")

    monkeypatch.setattr("app.services.guest_photos.delete_guest_objects", boom)
    r = await _add(client, owner, gid, entry_date="2026-12-02")
    gp = await _get(GuestPhoto, gid)
    assert gp.status == "added" and str(gp.photo_id) == r.json()["photo_id"]
    assert len(objects(did)) == 2
    monkeypatch.undo()
    from app.core.database import get_session_factory
    from app.services.guest_photos import sweep

    later = datetime.now(tz=UTC) + timedelta(days=31)
    async with get_session_factory()() as s:
        assert (await sweep(s, later))["expired"] == 1
        await s.commit()
    assert objects(did) == []


# ---------------------------------------------------------------------------
# Deleting
# ---------------------------------------------------------------------------


async def test_manager_delete_removes_objects_and_row(client, objects):
    owner, did, token = await _live_request(client, "gr-del@example.com")
    gid = await _ready(client, token, did)
    assert len(objects(did)) == 2
    assert (await client.delete(f"/v1/guest-photos/{gid}", headers=owner)).status_code == 204
    assert objects(did) == []
    assert await _rows(GuestPhoto) == []
    assert (await client.delete(f"/v1/guest-photos/{gid}", headers=owner)).status_code == 404


async def test_manager_delete_while_processing_removes_upload(client, objects):
    owner, did, token = await _live_request(client, "gr-del2@example.com")
    secret = await _sender(client, token)
    gid = (await _upload(client, token, secret)).json()["id"]
    assert len(objects(did)) == 1
    assert (await client.delete(f"/v1/guest-photos/{gid}", headers=owner)).status_code == 204
    assert objects(did) == []


async def test_manager_cannot_delete_an_added_photo(client):
    owner, did, token = await _live_request(client, "gr-del3@example.com")
    gid = await _ready(client, token, did)
    await _add(client, owner, gid, entry_date="2026-12-02")
    r = await client.delete(f"/v1/guest-photos/{gid}", headers=owner)
    assert r.status_code == 409 and r.json()["error"]["message"] == "photo_kept"


# ---------------------------------------------------------------------------
# The sweep
# ---------------------------------------------------------------------------


async def _sweep(now=None) -> dict:
    from app.core.database import get_session_factory
    from app.services.guest_photos import sweep

    async with get_session_factory()() as s:
        out = await sweep(s, now)
        await s.commit()
    return out


async def test_sweep_deletes_after_30_days_any_status(client, objects):
    owner, did, token = await _live_request(client, "gr-sw@example.com")
    ready = await _ready(client, token, did, name="A")
    secret = await _sender(client, token, "B")
    processing = (await _upload(client, token, secret)).json()["id"]
    failed = (await _upload(client, token, secret)).json()["id"]
    await _sql(update(GuestPhoto).where(GuestPhoto.id == uuid.UUID(failed)).values(status="failed"))
    added = await _ready(client, token, did, name="C")
    await _add(client, owner, added, entry_date="2026-12-02")
    stamp = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)
    await _sql(update(GuestPhoto).values(created_at=stamp))

    out = await _sweep(stamp + timedelta(days=29, hours=23))
    assert out["expired"] == 0
    assert len(await _rows(GuestPhoto)) == 4
    assert len(objects(did)) == 4  # ready (2) + two uploads still stored

    out = await _sweep(stamp + timedelta(days=31))
    assert out["expired"] == 4
    assert await _rows(GuestPhoto) == []
    assert objects(did) == []
    assert {ready, processing, failed, added}  # all gone above
    # The photo already added to the diary is not touched.
    assert len(await _rows(Photo, Photo.source == "guest")) == 1


async def test_sweep_requeues_stuck_processing(client, queued):
    _, did, token = await _live_request(client, "gr-stuck@example.com")
    secret = await _sender(client, token)
    stuck = (await _upload(client, token, secret)).json()["id"]
    fresh = (await _upload(client, token, secret)).json()["id"]
    queued.clear()
    now = datetime.now(tz=UTC)
    await _sql(
        update(GuestPhoto)
        .where(GuestPhoto.id == uuid.UUID(stuck))
        .values(created_at=now - timedelta(minutes=16))
    )
    out = await _sweep(now)
    assert out["requeued"] == 1
    assert queued == [uuid.UUID(stuck)]
    assert fresh not in [str(q) for q in queued]


async def test_sweep_gives_up_after_three_attempts(client, queued, objects):
    _, did, token = await _live_request(client, "gr-giveup@example.com")
    secret = await _sender(client, token)
    tried2 = (await _upload(client, token, secret)).json()["id"]
    tried3 = (await _upload(client, token, secret)).json()["id"]
    queued.clear()
    now = datetime.now(tz=UTC)
    old = now - timedelta(minutes=16)
    await _sql(update(GuestPhoto).where(GuestPhoto.id == uuid.UUID(tried2)).values(
        created_at=old, attempts=2))  # fmt: skip
    await _sql(update(GuestPhoto).where(GuestPhoto.id == uuid.UUID(tried3)).values(
        created_at=old, attempts=3))  # fmt: skip
    out = await _sweep(now)
    assert out["requeued"] == 1
    assert queued == [uuid.UUID(tried2)]
    gp = await _get(GuestPhoto, tried3)
    assert gp.status == "failed" and gp.upload_s3_key is None
    assert objects(did) == [f"guest/{did}/{tried2}_upload.enc"]


async def test_a_normal_run_counts_one_attempt(client):
    _, did, token = await _live_request(client, "gr-att@example.com")
    gid = await _ready(client, token, did)
    gp = await _get(GuestPhoto, gid)
    assert (gp.status, gp.attempts) == ("ready", 1)
    await _process(gid)  # a second run does nothing, and does not count
    assert (await _get(GuestPhoto, gid)).attempts == 1


async def test_sweep_removes_empty_old_senders(client):
    _, did, token = await _live_request(client, "gr-send@example.com")
    s_old_empty = await _sender(client, token, "Old empty")
    await _sender(client, token, "New empty")
    s_old_full = await _sender(client, token, "Old full")
    await _upload(client, token, s_old_full)
    now = datetime.now(tz=UTC)
    old = now - timedelta(days=31)
    await _sql(
        update(GuestPhotoSender).where(GuestPhotoSender.name.like("Old%")).values(created_at=old)
    )
    out = await _sweep(now)
    assert out["senders"] == 1
    names = sorted(s.name for s in await _rows(GuestPhotoSender))
    assert names == ["New empty", "Old full"]
    assert s_old_empty  # its secret no longer works
    r = await client.get(f"/v1/public/{token}/photos", headers={"X-Photo-Secret": s_old_empty})
    assert r.status_code == 404


async def test_beat_entry_and_task_registered():
    from app.workers import beat_tasks  # noqa: F401
    from app.workers.celery_app import celery_app

    entry = celery_app.conf.beat_schedule["sweep-guest-photos"]
    assert entry["task"] == "app.workers.beat_tasks.sweep_guest_photos"
    assert entry["schedule"] == timedelta(minutes=10)
    assert "app.workers.beat_tasks.sweep_guest_photos" in celery_app.tasks


# ---------------------------------------------------------------------------
# Deleting the source
# ---------------------------------------------------------------------------


async def test_deleting_party_keeps_waiting_photos(client, objects):
    owner, did, party, token = await _live_party(client, "gr-dp@example.com")
    gid = await _ready(client, token, did)
    assert (await client.delete(f"/v1/parties/{party['id']}", headers=owner)).status_code == 204
    gp = await _get(GuestPhoto, gid)
    assert gp.status == "ready"
    assert len(objects(did)) == 2
    sender = (await _rows(GuestPhotoSender))[0]
    assert sender.party_id is None and sender.source_kind == "party"
    assert len((await _queue(client, owner, did))["photos"]) == 1


async def test_turning_request_off_keeps_photos(client):
    owner, did, token = await _live_request(client, "gr-off@example.com")
    gid = await _ready(client, token, did)
    from app.models import PhotoRequest

    req = (await _rows(PhotoRequest))[0]
    assert (await client.delete(f"/v1/photo-requests/{req.id}", headers=owner)).status_code == 204
    assert [p["id"] for p in (await _queue(client, owner, did))["photos"]] == [gid]


# ---------------------------------------------------------------------------
# The invitation page and the banner
# ---------------------------------------------------------------------------


async def test_party_out_guest_photo_count_managers_only(client):
    owner, did, party, token = await _live_party(client, "gr-cnt@example.com")
    await set_tier("gr-cnt@example.com", "family")
    await _ready(client, token, did)
    await _ready(client, token, did, name="Other")
    secret = await _sender(client, token, "Third")
    await _upload(client, token, secret)  # processing: not counted
    editor = await _member(client, owner, did, "gr-cnt-e@example.com", "editor")
    viewer = await _member(client, owner, did, "gr-cnt-v@example.com", "viewer")
    got = (await client.get(f"/v1/parties/{party['id']}", headers=owner)).json()
    assert got["guest_photo_count"] == 2
    got = (await client.get(f"/v1/parties/{party['id']}", headers=editor)).json()
    assert got["guest_photo_count"] == 2
    got = (await client.get(f"/v1/parties/{party['id']}", headers=viewer)).json()
    assert got["guest_photo_count"] is None


async def test_diary_out_guest_photos_waiting_managers_only(client):
    owner, did, token = await _live_request(client, "gr-ban@example.com")
    await _sql(update(Diary).where(Diary.id == uuid.UUID(did)).values(timezone="Pacific/Auckland"))
    oldest = await _ready(client, token, did, name="A")
    await _ready(client, token, did, name="B")
    at = datetime(2026, 11, 20, 23, 30, tzinfo=UTC)  # the 21st in Auckland
    await _sql(update(GuestPhoto).where(GuestPhoto.id == uuid.UUID(oldest)).values(created_at=at))
    editor = await _member(client, owner, did, "gr-ban-e@example.com", "editor")
    viewer = await _member(client, owner, did, "gr-ban-v@example.com", "viewer")
    expected = {"waiting": 2, "first_delete_after": "2026-12-21"}
    for who in (owner, editor):
        one = (await client.get(f"/v1/diaries/{did}", headers=who)).json()
        assert one["guest_photos"] == expected
        listed = next(
            d for d in (await client.get("/v1/diaries", headers=who)).json() if d["id"] == did
        )
        assert listed["guest_photos"] == expected
    one = (await client.get(f"/v1/diaries/{did}", headers=viewer)).json()
    assert "guest_photos" not in one
    listed = next(
        d for d in (await client.get("/v1/diaries", headers=viewer)).json() if d["id"] == did
    )
    assert "guest_photos" not in listed


async def test_diary_out_guest_photos_null_when_none_ready(client):
    owner, did, token = await _live_request(client, "gr-none@example.com")
    assert (await client.get(f"/v1/diaries/{did}", headers=owner)).json()["guest_photos"] is None
    secret = await _sender(client, token)
    await _upload(client, token, secret)  # processing
    failed = (await _upload(client, token, secret)).json()["id"]
    await _sql(update(GuestPhoto).where(GuestPhoto.id == uuid.UUID(failed)).values(status="failed"))
    added = await _ready(client, token, did, name="C")
    await _add(client, owner, added, entry_date="2026-12-02")
    assert (await client.get(f"/v1/diaries/{did}", headers=owner)).json()["guest_photos"] is None


async def test_diary_list_guest_photos_one_query(client):
    owner, did, token = await _live_request(client, "gr-q@example.com")
    await _ready(client, token, did)
    for name in ("Two", "Three"):
        r = await client.post("/v1/diaries", json={"name": name, "timezone": "UTC"}, headers=owner)
        assert r.status_code == 201, r.text
    from app.core.database import get_engine

    statements: list[str] = []

    def spy(conn, cursor, statement, params, context, executemany):
        statements.append(statement)

    engine = get_engine().sync_engine
    event.listen(engine, "before_cursor_execute", spy)
    try:
        r = await client.get("/v1/diaries", headers=owner)
    finally:
        event.remove(engine, "before_cursor_execute", spy)
    assert r.status_code == 200 and len(r.json()) == 3
    touching = [s for s in statements if "guest_photos" in s]
    assert len(touching) == 1, touching
    assert "GROUP BY" in touching[0].upper()


# Row 100: an entry made from a guest photo records who added it, so it is a new draft for
# everyone else in the diary and not for them.
async def test_add_to_new_entry_records_who_added_it(client, monkeypatch):
    monkeypatch.setattr("app.workers.tasks.queue_location_refresh", lambda _id: None)
    owner, did, token = await _live_request(client, "gr-who@example.com")
    gid = await _ready(client, token, did)
    editor = await _member(client, owner, did, "gr-who-e@example.com", "editor")
    r = await _add(client, editor, gid, entry_date="2026-11-30")
    from app.models import Entry

    editor_id = (await client.get("/v1/auth/me", headers=editor)).json()["id"]
    entry = await _get(Entry, r.json()["entry_id"])
    assert str(entry.created_by_user_id) == editor_id
