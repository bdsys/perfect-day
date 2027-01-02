"""Guest photos through link-only pages: senders, uploads, caps, the worker, memory bounds.

People with no account send photos of a child to a small shared home server, so these
tests look hard at what must never happen: an upload outside the invitation's window,
a stranger seeing someone else's photos, a refused or deleted photo leaving an object
behind (Review Focus 4), two uploads both taking the last slot (Review Focus 3), and
two decodes or more than four upload bodies held at once (Review Focus 1).
"""

from __future__ import annotations

import asyncio
import threading
import uuid
from datetime import UTC, datetime, timedelta
from io import BytesIO
from unittest.mock import patch

import pytest
from PIL import Image
from sqlalchemy import func, select, update

from app.models import Diary, GuestPhoto, GuestPhotoSender, Party, User
from tests.integration.party_helpers import _new_party, _owner, _publish, _token_of

NOW = "app.routers.v1.public._now"
REENCODE_LOCK = "guest-photo-reencode"


def _err(r) -> str:
    return r.json()["error"]["message"]


async def _sql(stmt) -> None:
    from app.core.database import get_session_factory

    async with get_session_factory()() as s:
        await s.execute(stmt)
        await s.commit()


async def _rows(model, *where):
    from app.core.database import get_session_factory

    async with get_session_factory()() as s:
        return list((await s.execute(select(model).where(*where))).scalars().all())


def _jpeg(color=(200, 40, 40), size=(32, 24)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture(autouse=True)
def queued(monkeypatch):
    """Uploads queue the worker; record instead, and run the async body directly."""
    ids: list[uuid.UUID] = []
    monkeypatch.setattr(
        "app.workers.guest_photos.queue_guest_photo", lambda gid: ids.append(uuid.UUID(str(gid)))
    )
    return ids


@pytest.fixture
def objects(s3_client, photos_bucket):
    def _list(did: str) -> list[str]:
        resp = s3_client.list_objects_v2(Bucket=photos_bucket, Prefix=f"guest/{did}/")
        return sorted(o["Key"] for o in resp.get("Contents", []))

    return _list


async def _process(gid) -> None:
    from app.workers.guest_photos import process_guest_photo_now

    await process_guest_photo_now(uuid.UUID(str(gid)))


async def _live_party(client, email, *, tz="UTC", party_date=None, start="00:00:00"):
    owner, did = await _owner(client, email, name="Mum")
    if tz != "UTC":
        await _sql(update(Diary).where(Diary.id == uuid.UUID(did)).values(timezone=tz))
    party_date = party_date or datetime.now(tz=UTC).date().isoformat()
    party = await _new_party(client, owner, did, party_date=party_date, start_time=start)
    await _publish(client, owner, party["id"])
    return owner, did, party, await _token_of(client, owner, party["id"])


async def _live_request(client, email, day=None, *, owner=None, did=None):
    if owner is None:
        owner, did = await _owner(client, email, tier="family", name="Mum")
    r = await client.post(
        f"/v1/diaries/{did}/photo-requests",
        json={"day": day or datetime.now(tz=UTC).date().isoformat()},
        headers=owner,
    )
    assert r.status_code == 201, r.text
    return owner, did, r.json()["link"]["token"]


async def _sender(client, token, name="Gran", expect=201):
    r = await client.post(f"/v1/public/{token}/photo-senders", json={"name": name})
    assert r.status_code == expect, r.text
    return r.json().get("secret") if expect == 201 else r


async def _upload(client, token, secret, body=None, expect=201, upload_id=None):
    headers = {"X-Photo-Secret": secret, "Content-Type": "application/octet-stream"}
    if upload_id is not None:
        headers["X-Upload-Id"] = str(upload_id)
    r = await client.post(
        f"/v1/public/{token}/photos",
        content=_jpeg() if body is None else body,
        headers=headers,
    )
    assert r.status_code == expect, r.text
    return r


async def _mine(client, token, secret):
    r = await client.get(f"/v1/public/{token}/photos", headers={"X-Photo-Secret": secret})
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------------------
# The invitation window
# ---------------------------------------------------------------------------


def _utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)


@pytest.mark.parametrize(
    ("start", "closed_utc", "open_utc"),
    [
        # 14:00 NZDT (UTC+13) is 01:00 UTC the same day.
        ("14:00:00", _utc(2026, 12, 14, 0, 59), _utc(2026, 12, 14, 1, 0)),
        # 08:00 NZDT is 19:00 UTC the evening before: UTC's date is still the 13th.
        ("08:00:00", _utc(2026, 12, 13, 18, 59), _utc(2026, 12, 13, 19, 0)),
    ],
)
async def test_party_photos_closed_before_start_open_after(
    client, monkeypatch, start, closed_utc, open_utc
):
    _, _, _, token = await _live_party(
        client, f"gp-win-{start[:2]}@example.com", tz="Pacific/Auckland",
        party_date="2026-12-14", start=start,
    )  # fmt: skip
    monkeypatch.setattr(NOW, lambda: closed_utc)
    r = await _sender(client, token, expect=409)
    assert _err(r) == "photos_closed"
    assert (await client.get(f"/v1/public/{token}")).json()["party"]["photos_open"] is False
    monkeypatch.setattr(NOW, lambda: open_utc)
    secret = await _sender(client, token)
    await _upload(client, token, secret)


async def test_uploads_close_when_party_not_open_but_own_routes_work(client, monkeypatch):
    _, _, party, token = await _live_party(
        client, "gp-own-open@example.com", party_date="2026-12-14"
    )
    monkeypatch.setattr(NOW, lambda: datetime(2026, 12, 14, 12, 0, tzinfo=UTC))
    secret = await _sender(client, token)
    await _upload(client, token, secret)
    # Cancelled: uploads close, but the sender's own list still works.
    await _sql(
        update(Party).where(Party.id == uuid.UUID(party["id"])).values(cancelled_at=func.now())
    )
    r = await _upload(client, token, secret, expect=409)
    assert _err(r) == "photos_closed"
    assert len((await _mine(client, token, secret))["photos"]) == 1


async def test_cancelled_party_takes_no_photos(client):
    owner, _, party, token = await _live_party(client, "gp-cancel@example.com")
    secret = await _sender(client, token)
    assert (
        await client.post(f"/v1/parties/{party['id']}/cancel", headers=owner)
    ).status_code == 200
    r = await _sender(client, token, expect=409)
    assert _err(r) == "photos_closed"
    r = await _upload(client, token, secret, expect=409)
    assert _err(r) == "photos_closed"
    assert (await client.get(f"/v1/public/{token}")).json()["party"]["photos_open"] is False


async def test_expired_party_link_dead(client, monkeypatch):
    _, _, _, token = await _live_party(client, "gp-exp@example.com", party_date="2026-12-14")
    monkeypatch.setattr(NOW, lambda: datetime(2026, 12, 21, 12, 0, tzinfo=UTC))  # date + 7
    secret = await _sender(client, token)
    monkeypatch.setattr(NOW, lambda: datetime(2026, 12, 22, 12, 0, tzinfo=UTC))  # date + 8
    h = {"X-Photo-Secret": secret}
    responses = [
        await client.get(f"/v1/public/{token}"),
        await client.post(f"/v1/public/{token}/photo-senders", json={"name": "X"}),
        await client.post(f"/v1/public/{token}/photos", content=_jpeg(), headers=h),
        await client.get(f"/v1/public/{token}/photos", headers=h),
    ]
    for r in responses:
        assert r.status_code == 404, r.text
        assert _err(r) == "link_inactive"


async def test_photo_request_dead_after_its_week_or_when_turned_off(client, monkeypatch):
    owner, did, token = await _live_request(client, "gp-req-dead@example.com")
    secret = await _sender(client, token)
    monkeypatch.setattr(NOW, lambda: datetime.now(tz=UTC) + timedelta(days=7, minutes=1))
    r = await client.get(f"/v1/public/{token}/photos", headers={"X-Photo-Secret": secret})
    assert r.status_code == 404 and _err(r) == "link_inactive"
    monkeypatch.undo()
    req_id = (await client.get(f"/v1/diaries/{did}/photo-requests", headers=owner)).json()[0]["id"]
    assert (await client.delete(f"/v1/photo-requests/{req_id}", headers=owner)).status_code == 204
    r = await client.post(f"/v1/public/{token}/photo-senders", json={"name": "X"})
    assert r.status_code == 404 and _err(r) == "link_inactive"


async def test_wish_list_link_takes_no_photos(client):
    from tests.integration.wish_list_helpers import _new_list
    from tests.integration.wish_list_helpers import _token_of as _list_token

    owner, did = await _owner(client, "gp-wl@example.com", name="Mum")
    wl = await _new_list(client, owner, did)
    assert (
        await client.post(f"/v1/wish-lists/{wl['id']}/publish", headers=owner)
    ).status_code == 200
    token = await _list_token(client, owner, wl["id"])
    r = await client.post(f"/v1/public/{token}/photo-senders", json={"name": "X"})
    assert r.status_code == 404 and _err(r) == "link_inactive"


# ---------------------------------------------------------------------------
# Senders, uploading, the sender's own view
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["", "   ", "x" * 61])
async def test_sender_name_rules(client, name):
    _, _, token = await _live_request(client, f"gp-name-{len(name)}@example.com")
    r = await _sender(client, token, name=name, expect=422)
    assert _err(r) == "invalid_name"


async def test_request_upload_round_trip(client, queued, objects):
    _, did, token = await _live_request(client, "gp-rt@example.com")
    r = await client.post(f"/v1/public/{token}/photo-senders", json={"name": "  Gran  "})
    assert r.status_code == 201, r.text
    assert set(r.json()) == {"sender_id", "secret"}
    secret = r.json()["secret"]
    sender = (await _rows(GuestPhotoSender))[0]
    assert sender.name == "Gran" and sender.source_kind == "photo_request"
    assert sender.secret_hash != secret

    r = await _upload(client, token, secret)
    assert set(r.json()) == {"id", "status"} and r.json()["status"] == "processing"
    gid = r.json()["id"]
    assert queued == [uuid.UUID(gid)]
    assert objects(did) == [f"guest/{did}/{gid}_upload.enc"]
    listed = await _mine(client, token, secret)
    assert listed["name"] == "Gran"
    assert [(p["id"], p["status"]) for p in listed["photos"]] == [(gid, "processing")]

    await _process(gid)

    listed = await _mine(client, token, secret)
    assert [(p["id"], p["status"]) for p in listed["photos"]] == [(gid, "ready")]
    assert set(listed["photos"][0]) == {"id", "status", "created_at"}
    assert objects(did) == sorted([f"guest/{did}/{gid}.enc", f"guest/{did}/{gid}_thumb.enc"])
    r = await client.get(
        f"/v1/public/{token}/photos/{gid}/thumb", headers={"X-Photo-Secret": secret}
    )
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    assert Image.open(BytesIO(r.content)).format == "JPEG"
    assert r.headers["cache-control"] == "no-store"
    gp = (await _rows(GuestPhoto))[0]
    assert gp.upload_s3_key is None and gp.bytes and gp.bytes > 0


async def test_stored_objects_are_ciphertext(client, objects, s3_client, photos_bucket):
    _, did, token = await _live_request(client, "gp-enc@example.com")
    secret = await _sender(client, token)
    body = _jpeg()
    gid = (await _upload(client, token, secret, body=body)).json()["id"]
    raw = s3_client.get_object(Bucket=photos_bucket, Key=f"guest/{did}/{gid}_upload.enc")
    stored = raw["Body"].read()
    assert stored[:4] == b"PD02" and body[:64] not in stored
    # The upload has its own subkey: under the full image's purpose it does not decrypt,
    # so the upload and the re-encoded image never share a key and nonce.
    from cryptography.exceptions import InvalidTag

    from app.core.photo_crypto import PURPOSE_FULL, PURPOSE_UPLOAD, decrypt_stream, unwrap_dek

    dek = unwrap_dek((await _rows(GuestPhoto))[0].dek_ciphertext, uuid.UUID(did))
    assert decrypt_stream(stored, dek, PURPOSE_UPLOAD) == body
    with pytest.raises(InvalidTag):
        decrypt_stream(stored, dek, PURPOSE_FULL)
    await _process(gid)
    for key in objects(did):
        blob = s3_client.get_object(Bucket=photos_bucket, Key=key)["Body"].read()
        assert blob[:4] == b"PD02" and b"\xff\xd8\xff" not in blob[:16]


async def test_upload_rejects_non_image_415_and_stores_nothing(client, objects, queued):
    _, did, token = await _live_request(client, "gp-415@example.com")
    secret = await _sender(client, token)
    r = await _upload(client, token, secret, body=b"%PDF-1.7\n" + b"0" * 200, expect=415)
    assert _err(r) == "unsupported_mime"
    assert objects(did) == []
    assert await _rows(GuestPhoto) == []
    assert queued == []


async def test_upload_over_50mb_413(client, objects):
    from app.services.photos import MAX_BYTES

    _, did, token = await _live_request(client, "gp-413@example.com")
    secret = await _sender(client, token)
    body = _jpeg() + b"\x00" * (MAX_BYTES + 1)
    r = await _upload(client, token, secret, body=body, expect=413)
    assert _err(r) == "size_exceeds_limit"
    assert objects(did) == []
    # The slot was given back: the next upload goes through.
    await _upload(client, token, secret)


async def test_upload_without_secret_or_with_wrong_one_404(client, objects):
    _, did, token = await _live_request(client, "gp-nosecret@example.com")
    await _sender(client, token)
    r = await client.post(f"/v1/public/{token}/photos", content=_jpeg())
    assert r.status_code == 404 and _err(r) == "sender_not_found"
    r = await _upload(client, token, "not-a-secret", expect=404)
    assert _err(r) == "sender_not_found"
    assert objects(did) == []


def _watched_body(data: bytes) -> tuple[object, list[int]]:
    """A request body that records whether the route started reading it."""
    read: list[int] = []

    async def body():
        read.append(1)
        yield data

    return body(), read


def _slots_free() -> bool:
    from app.routers.v1 import public

    return public.GUEST_UPLOAD_SLOTS._value == 3


@pytest.mark.parametrize(
    ("case", "error"),
    [
        ("no_link", "link_inactive"),
        ("no_secret", "sender_not_found"),
        ("wrong_secret", "sender_not_found"),
    ],
)
async def test_link_and_sender_checked_before_the_body_is_read(client, objects, case, error):
    """Someone with no link or no sender must not hold an upload slot while a body of up
    to 50 MB is read: the route checks the path and X-Photo-Secret first."""
    _, did, token = await _live_request(client, f"gp-early-{case}@example.com")
    await _sender(client, token)
    path_token = "not-a-real-token" if case == "no_link" else token
    headers = {"Content-Type": "application/octet-stream"}
    if case == "wrong_secret":
        headers["X-Photo-Secret"] = "not-a-secret"
    body, read = _watched_body(_jpeg())
    r = await client.post(f"/v1/public/{path_token}/photos", content=body, headers=headers)
    assert r.status_code == 404, r.text
    assert _err(r) == error
    assert read == []  # refused before a byte of the body was read
    assert _slots_free()
    assert objects(did) == []


async def test_slot_given_back_after_every_refusal(client, objects, monkeypatch):
    from app.services import guest_photos as guest_svc
    from app.services.photos import MAX_BYTES

    _, did, token = await _live_request(client, "gp-slot-back@example.com")
    secret = await _sender(client, token)
    r = await _upload(client, token, secret, body=b"%PDF-1.7\n" + b"0" * 200, expect=415)
    assert _err(r) == "unsupported_mime" and _slots_free()
    r = await _upload(client, token, secret, body=_jpeg() + b"\x00" * (MAX_BYTES + 1), expect=413)
    assert _err(r) == "size_exceeds_limit" and _slots_free()
    monkeypatch.setattr(guest_svc, "MAX_PER_SENDER", 0)
    r = await _upload(client, token, secret, expect=409)
    assert _err(r) == "sender_full" and _slots_free()
    assert objects(did) == []
    assert await _rows(GuestPhoto) == []


async def test_client_disconnect_mid_body_frees_the_slot(client, objects):
    """A guest whose phone drops off the Wi-Fi mid-upload gives the slot back."""
    _, did, token = await _live_request(client, "gp-disconnect@example.com")
    secret = await _sender(client, token)
    app = client._transport.app
    messages = [{"type": "http.request", "body": _jpeg()[:10], "more_body": True}]

    async def receive():
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    sent: list[dict] = []

    async def send(message):
        sent.append(message)

    path = f"/v1/public/{token}/photos"
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", b"test"),
            (b"content-type", b"application/octet-stream"),
            (b"x-photo-secret", secret.encode()),
        ],
        "client": ("127.0.0.1", 50000),
        "server": ("test", 80),
    }
    try:
        await app(scope, receive, send)
    except Exception:  # noqa: BLE001 — Starlette re-raises the ClientDisconnect
        pass
    assert messages == []  # the route did start reading the body
    assert _slots_free()
    assert objects(did) == []
    assert await _rows(GuestPhoto) == []


async def test_body_read_deadline_408_frees_the_slot(client, objects, monkeypatch):
    """A body trickled in slowly cannot hold a slot for ever: no read timeout exists in
    Caddy or uvicorn, so the route sets its own."""
    from app.routers.v1 import public

    monkeypatch.setattr(public, "GUEST_BODY_READ_SECONDS", 0.3)
    _, did, token = await _live_request(client, "gp-trickle@example.com")
    secret = await _sender(client, token)
    body = _jpeg()

    async def trickle():
        yield body[:10]
        await asyncio.sleep(30)
        yield body[10:]

    r = await client.post(
        f"/v1/public/{token}/photos", content=trickle(), headers={"X-Photo-Secret": secret}
    )
    assert r.status_code == 408, r.text
    assert _err(r) == "body_timeout"
    assert _slots_free()
    assert objects(did) == []
    assert await _rows(GuestPhoto) == []


async def _idle_in_transaction() -> int:
    from sqlalchemy import text

    from app.core.database import get_session_factory

    async with get_session_factory()() as s:
        return (
            await s.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
                    " AND state LIKE 'idle in transaction%'"
                )
            )
        ).scalar_one()


async def test_no_transaction_held_while_reading_and_link_rechecked_after(client, objects):
    """While the body is read no database connection idles in a transaction; a link
    turned off during the read refuses the upload and stores nothing."""
    owner, did, token = await _live_request(client, "gp-recheck@example.com")
    secret = await _sender(client, token)
    started, release = asyncio.Event(), asyncio.Event()
    body = _jpeg()

    async def slow_body():
        started.set()
        yield body[:10]
        await release.wait()
        yield body[10:]

    upload = asyncio.create_task(
        client.post(
            f"/v1/public/{token}/photos", content=slow_body(), headers={"X-Photo-Secret": secret}
        )
    )
    try:
        await asyncio.wait_for(started.wait(), 5)
        await asyncio.sleep(0.1)
        assert await _idle_in_transaction() == 0
        requests_ = (await client.get(f"/v1/diaries/{did}/photo-requests", headers=owner)).json()
        r = await client.delete(f"/v1/photo-requests/{requests_[0]['id']}", headers=owner)
        assert r.status_code == 204, r.text
    finally:
        release.set()
        r = await upload
    assert r.status_code == 404, r.text
    assert _err(r) == "link_inactive"
    assert _slots_free()
    assert objects(did) == []
    assert await _rows(GuestPhoto) == []


async def test_busy_503_exposes_retry_after_cross_origin(client, monkeypatch):
    """The web page is on another origin: it can read Retry-After only if CORS exposes it."""
    from app.routers.v1 import public

    monkeypatch.setattr(public, "GUEST_UPLOAD_SLOTS", asyncio.Semaphore(0))
    r = await client.post(
        "/v1/public/any-token/photos",
        content=_jpeg(),
        headers={"Origin": "http://localhost:3000"},
    )
    assert r.status_code == 503 and _err(r) == "busy"
    assert r.headers["access-control-allow-origin"] == "http://localhost:3000"
    exposed = [
        h.strip().lower() for h in r.headers.get("access-control-expose-headers", "").split(",")
    ]
    assert "retry-after" in exposed


# ---------------------------------------------------------------------------
# Caps
# ---------------------------------------------------------------------------


async def test_sender_cap_20(client, objects):
    _, did, token = await _live_request(client, "gp-cap20@example.com")
    secret = await _sender(client, token)
    ids = [(await _upload(client, token, secret)).json()["id"] for _ in range(20)]
    before = objects(did)
    r = await _upload(client, token, secret, expect=409)
    assert _err(r) == "sender_full"
    assert objects(did) == before
    # Deleting one frees its slot.
    h = {"X-Photo-Secret": secret}
    assert (
        await client.delete(f"/v1/public/{token}/photos/{ids[0]}", headers=h)
    ).status_code == 204
    await _upload(client, token, secret)
    # Another sender on the same link is not held by the first one's cap.
    await _upload(client, token, await _sender(client, token, name="Grandad"))


async def test_link_cap_200(client, monkeypatch, objects):
    monkeypatch.setattr("app.services.guest_photos.MAX_PER_LINK", 3)
    owner, did, token = await _live_request(client, "gp-cap200@example.com")
    a = await _sender(client, token, name="A")
    b = await _sender(client, token, name="B")
    await _upload(client, token, a)
    await _upload(client, token, a)
    await _upload(client, token, b)
    before = objects(did)
    r = await _upload(client, token, b, expect=409)
    assert _err(r) == "link_full"
    assert objects(did) == before
    # Another link in the same diary has its own count.
    _, _, other = await _live_request(client, "", owner=owner, did=did)
    await _upload(client, other, await _sender(client, other))


async def test_diary_pending_cap_500(client, monkeypatch, objects):
    monkeypatch.setattr("app.services.guest_photos.MAX_PENDING_PER_DIARY", 2)
    owner, did, token = await _live_request(client, "gp-cap500@example.com")
    _, _, other = await _live_request(client, "", owner=owner, did=did)
    first = (await _upload(client, token, await _sender(client, token))).json()["id"]
    await _upload(client, other, await _sender(client, other))
    before = objects(did)
    late = await _sender(client, other, name="Late")
    r = await _upload(client, other, late, expect=409)
    assert _err(r) == "diary_full"
    assert objects(did) == before
    # Only photos waiting for review count: one added frees a place.
    await _sql(update(GuestPhoto).where(GuestPhoto.id == uuid.UUID(first)).values(status="added"))
    await _upload(client, other, late)


async def test_concurrent_last_slot(client, monkeypatch, objects):
    """Both uploads have stored their object before either takes the diary lock."""
    import app.services.guest_photos as svc

    _, did, token = await _live_request(client, "gp-race@example.com")
    secret = await _sender(client, token)
    for _ in range(19):
        await _upload(client, token, secret)

    barrier = threading.Barrier(2, timeout=20)
    real_put = svc.put_object_bytes

    def put_together(key, body, *a, **k):
        real_put(key, body, *a, **k)
        barrier.wait()

    monkeypatch.setattr(svc, "put_object_bytes", put_together)
    h = {"X-Photo-Secret": secret}
    r1, r2 = await asyncio.gather(
        client.post(f"/v1/public/{token}/photos", content=_jpeg((1, 2, 3)), headers=h),
        client.post(f"/v1/public/{token}/photos", content=_jpeg((4, 5, 6)), headers=h),
    )
    assert sorted([r1.status_code, r2.status_code]) == [201, 409]
    loser = r1 if r1.status_code == 409 else r2
    assert _err(loser) == "sender_full"
    assert len(await _rows(GuestPhoto)) == 20
    assert len(objects(did)) == 20


# ---------------------------------------------------------------------------
# Sent again after a cut-off (row 163)
# ---------------------------------------------------------------------------


async def test_same_upload_id_twice_stores_one_photo(client, objects, queued):
    _, did, token = await _live_request(client, "gp-again@example.com")
    secret = await _sender(client, token)
    uid = uuid.uuid4()
    first = (await _upload(client, token, secret, upload_id=uid)).json()
    stored = objects(did)
    assert len(stored) == 1
    again = (await _upload(client, token, secret, upload_id=uid)).json()
    assert again == first
    assert [str(r.id) for r in await _rows(GuestPhoto)] == [first["id"]]
    assert objects(did) == stored
    assert queued == [uuid.UUID(first["id"])]
    # Once the worker has prepared it, the answer is still that photo, as it is now.
    await _process(first["id"])
    later = (await _upload(client, token, secret, upload_id=uid)).json()
    assert later == {"id": first["id"], "status": "ready"}
    assert len(await _rows(GuestPhoto)) == 1


async def test_empty_body_asks_whether_the_photo_arrived(client, objects, queued):
    _, did, token = await _live_request(client, "gp-ask@example.com")
    secret = await _sender(client, token)
    uid = uuid.uuid4()
    r = await _upload(client, token, secret, body=b"", upload_id=uid, expect=415)
    assert _err(r) == "unsupported_mime"
    assert objects(did) == [] and await _rows(GuestPhoto) == [] and queued == []
    first = (await _upload(client, token, secret, upload_id=uid)).json()
    asked = (await _upload(client, token, secret, body=b"", upload_id=uid)).json()
    assert asked == first
    assert len(await _rows(GuestPhoto)) == 1
    assert len(objects(did)) == 1
    assert queued == [uuid.UUID(first["id"])]


@pytest.mark.parametrize(
    ("cap", "error"),
    [
        ("MAX_PER_SENDER", "sender_full"),
        ("MAX_PER_LINK", "link_full"),
        ("MAX_PENDING_PER_DIARY", "diary_full"),
    ],
)
async def test_a_repeat_is_not_refused_when_full(client, objects, monkeypatch, cap, error):
    """The photo took its place the first time, be it the very last one."""
    monkeypatch.setattr(f"app.services.guest_photos.{cap}", 2)
    _, did, token = await _live_request(client, f"gp-again-{error}@example.com")
    secret = await _sender(client, token)
    await _upload(client, token, secret, upload_id=uuid.uuid4())
    uid = uuid.uuid4()
    last = (await _upload(client, token, secret, upload_id=uid)).json()
    assert (await _upload(client, token, secret, upload_id=uid)).json() == last
    r = await _upload(client, token, secret, upload_id=uuid.uuid4(), expect=409)
    assert _err(r) == error
    assert len(await _rows(GuestPhoto)) == 2
    assert len(objects(did)) == 2


async def test_two_copies_at_once_store_one_photo(client, monkeypatch, objects, queued):
    """Both copies have stored their object before either takes the diary lock, and only
    one place is left: the second must find the first, not a full page."""
    import app.services.guest_photos as svc

    monkeypatch.setattr(svc, "MAX_PER_SENDER", 1)
    _, did, token = await _live_request(client, "gp-again-race@example.com")
    secret = await _sender(client, token)
    barrier = threading.Barrier(2, timeout=20)
    real_put = svc.put_object_bytes

    def put_together(key, body, *a, **k):
        real_put(key, body, *a, **k)
        barrier.wait()

    monkeypatch.setattr(svc, "put_object_bytes", put_together)
    uid = uuid.uuid4()
    r1, r2 = await asyncio.gather(
        _upload(client, token, secret, upload_id=uid),
        _upload(client, token, secret, upload_id=uid),
    )
    assert r1.json() == r2.json()
    gid = r1.json()["id"]
    assert [str(r.id) for r in await _rows(GuestPhoto)] == [gid]
    assert objects(did) == [f"guest/{did}/{gid}_upload.enc"]
    assert queued == [uuid.UUID(gid)]


async def test_upload_id_is_only_the_senders_own(client, objects):
    owner, did, token = await _live_request(client, "gp-again-own@example.com")
    _, _, other = await _live_request(client, "", owner=owner, did=did)
    uid = uuid.uuid4()
    gran = await _sender(client, token)
    grandad = await _sender(client, token, name="Grandad")
    elsewhere = await _sender(client, other)
    first = (await _upload(client, token, gran, upload_id=uid)).json()["id"]
    # Asking with somebody else's id finds nothing, on this link or another.
    await _upload(client, token, grandad, body=b"", upload_id=uid, expect=415)
    await _upload(client, other, elsewhere, body=b"", upload_id=uid, expect=415)
    second = (await _upload(client, token, grandad, upload_id=uid)).json()["id"]
    third = (await _upload(client, other, elsewhere, upload_id=uid)).json()["id"]
    assert len({first, second, third}) == 3
    assert len(objects(did)) == 3


async def test_malformed_upload_id_422_and_none_stores_each_time(client, objects, queued):
    _, did, token = await _live_request(client, "gp-again-bad@example.com")
    secret = await _sender(client, token)
    await _upload(client, token, secret, upload_id="not-an-id", expect=422)
    assert objects(did) == [] and queued == []
    a = (await _upload(client, token, secret)).json()["id"]
    b = (await _upload(client, token, secret)).json()["id"]
    assert a != b and len(await _rows(GuestPhoto)) == 2


# ---------------------------------------------------------------------------
# The secret
# ---------------------------------------------------------------------------


async def test_secret_from_other_link_404(client):
    owner, did, token_a = await _live_request(client, "gp-other@example.com")
    _, _, token_b = await _live_request(client, "", owner=owner, did=did)
    secret_a = await _sender(client, token_a)
    gid = (await _upload(client, token_a, secret_a)).json()["id"]
    await _process(gid)
    h = {"X-Photo-Secret": secret_a}
    for r in (
        await client.get(f"/v1/public/{token_b}/photos", headers=h),
        await client.post(f"/v1/public/{token_b}/photos", content=_jpeg(), headers=h),
        await client.get(f"/v1/public/{token_b}/photos/{gid}/thumb", headers=h),
        await client.delete(f"/v1/public/{token_b}/photos/{gid}", headers=h),
    ):
        assert r.status_code == 404, r.text
        assert _err(r) == "sender_not_found"
    assert len(await _rows(GuestPhoto)) == 1


async def test_secret_in_query_string_ignored(client):
    _, _, token = await _live_request(client, "gp-query@example.com")
    secret = await _sender(client, token)
    r = await client.get(f"/v1/public/{token}/photos", params={"x_photo_secret": secret})
    assert r.status_code == 404
    assert _err(r) == "sender_not_found"


async def test_sender_sees_only_own_photos(client):
    _, _, token = await _live_request(client, "gp-own@example.com")
    a = await _sender(client, token, name="Aunt Bea")
    b = await _sender(client, token, name="Uncle Bo")
    a_id = (await _upload(client, token, a)).json()["id"]
    b_id = (await _upload(client, token, b)).json()["id"]
    await _process(a_id)
    await _process(b_id)
    mine_a = await _mine(client, token, a)
    mine_b = await _mine(client, token, b)
    assert mine_a["name"] == "Aunt Bea" and [p["id"] for p in mine_a["photos"]] == [a_id]
    assert mine_b["name"] == "Uncle Bo" and [p["id"] for p in mine_b["photos"]] == [b_id]
    r = await client.get(f"/v1/public/{token}/photos", headers={"X-Photo-Secret": a})
    assert "Uncle Bo" not in r.text and b_id not in r.text
    # Nor someone else's thumbnail or delete by id.
    ha = {"X-Photo-Secret": a}
    assert (
        await client.get(f"/v1/public/{token}/photos/{b_id}/thumb", headers=ha)
    ).status_code == 404
    assert (await client.delete(f"/v1/public/{token}/photos/{b_id}", headers=ha)).status_code == 404
    assert len(await _rows(GuestPhoto)) == 2


# ---------------------------------------------------------------------------
# Deleting
# ---------------------------------------------------------------------------


async def test_sender_delete_removes_objects(client, objects):
    _, did, token = await _live_request(client, "gp-del@example.com")
    secret = await _sender(client, token)
    h = {"X-Photo-Secret": secret}
    waiting = (await _upload(client, token, secret)).json()["id"]
    ready = (await _upload(client, token, secret)).json()["id"]
    await _process(ready)
    assert len(objects(did)) == 3
    for gid in (waiting, ready):
        r = await client.delete(f"/v1/public/{token}/photos/{gid}", headers=h)
        assert r.status_code == 204, r.text
    assert objects(did) == []
    assert await _rows(GuestPhoto) == []
    assert (await _mine(client, token, secret))["photos"] == []


async def test_sender_cannot_delete_added_photo(client, objects):
    _, did, token = await _live_request(client, "gp-kept@example.com")
    secret = await _sender(client, token)
    gid = (await _upload(client, token, secret)).json()["id"]
    await _process(gid)
    await _sql(update(GuestPhoto).where(GuestPhoto.id == uuid.UUID(gid)).values(status="added"))
    r = await client.delete(f"/v1/public/{token}/photos/{gid}", headers={"X-Photo-Secret": secret})
    assert r.status_code == 409
    assert _err(r) == "photo_kept"
    assert len(await _rows(GuestPhoto)) == 1
    assert [p["status"] for p in (await _mine(client, token, secret))["photos"]] == ["added"]


# ---------------------------------------------------------------------------
# The worker
# ---------------------------------------------------------------------------


async def test_failed_reencode_marks_failed_and_deletes_upload(client, objects):
    _, did, token = await _live_request(client, "gp-fail@example.com")
    secret = await _sender(client, token)
    broken = b"\xff\xd8\xff\xe0" + b"\x13" * 4000  # sniffs as JPEG, decodes as nothing
    gid = (await _upload(client, token, secret, body=broken)).json()["id"]
    assert len(objects(did)) == 1
    await _process(gid)
    assert objects(did) == []
    gp = (await _rows(GuestPhoto))[0]
    assert gp.status == "failed" and gp.upload_s3_key is None and gp.s3_key is None
    assert [p["status"] for p in (await _mine(client, token, secret))["photos"]] == ["failed"]
    r = await client.get(
        f"/v1/public/{token}/photos/{gid}/thumb", headers={"X-Photo-Secret": secret}
    )
    assert r.status_code == 404


async def test_worker_is_idempotent(client, objects, monkeypatch):
    import app.workers.guest_photos as worker

    _, did, token = await _live_request(client, "gp-idem@example.com")
    gid = (await _upload(client, token, await _sender(client, token))).json()["id"]
    calls = []
    real = worker.reencode_guest_photo
    monkeypatch.setattr(worker, "reencode_guest_photo", lambda *a: calls.append(1) or real(*a))
    await _process(gid)
    await _process(gid)
    assert calls == [1]
    assert objects(did) == sorted([f"guest/{did}/{gid}.enc", f"guest/{did}/{gid}_thumb.enc"])
    gp = (await _rows(GuestPhoto))[0]
    assert gp.status == "ready" and gp.upload_s3_key is None


async def test_worker_ignores_missing_row(client):
    await _process(uuid.uuid4())  # deleted before the worker ran: nothing to do, no error


async def test_delete_while_processing_leaves_no_objects(client, objects, monkeypatch):
    """The sender deletes the photo while the worker is decoding it."""
    import app.workers.guest_photos as worker

    _, did, token = await _live_request(client, "gp-delrace@example.com")
    secret = await _sender(client, token)
    gid = (await _upload(client, token, secret)).json()["id"]
    started, go = threading.Event(), threading.Event()
    real = worker.reencode_guest_photo

    def slow(*args):
        started.set()
        assert go.wait(20)
        return real(*args)

    monkeypatch.setattr(worker, "reencode_guest_photo", slow)
    task = asyncio.create_task(_process(gid))
    for _ in range(200):
        if started.is_set():
            break
        await asyncio.sleep(0.05)
    assert started.is_set()
    r = await client.delete(f"/v1/public/{token}/photos/{gid}", headers={"X-Photo-Secret": secret})
    assert r.status_code == 204, r.text
    go.set()
    await task
    assert objects(did) == []
    assert await _rows(GuestPhoto) == []


def test_task_retries_in_5s_when_lock_held(monkeypatch):
    """The Celery wrapper turns a held lock into a retry, forever, every 5 seconds."""
    from celery.exceptions import Retry

    import app.workers.guest_photos as worker

    def busy(coro):
        coro.close()
        raise worker.ReencodeBusy

    seen = {}

    def fake_retry(*a, **k):
        seen.update(k)
        raise Retry()

    monkeypatch.setattr(worker, "run_sync", busy)
    monkeypatch.setattr(worker.process_guest_photo, "retry", fake_retry)
    with pytest.raises(Retry):
        worker.process_guest_photo.run(str(uuid.uuid4()))
    assert seen["countdown"] == 5
    assert worker.process_guest_photo.max_retries is None


def test_worker_registered_with_celery():
    from app.workers.celery_app import celery_app

    assert "app.workers.guest_photos" in celery_app.conf.include
    import app.workers.guest_photos  # noqa: F401

    assert "app.workers.guest_photos.process_guest_photo" in celery_app.tasks


# ---------------------------------------------------------------------------
# The public page
# ---------------------------------------------------------------------------


async def test_public_page_photo_request_shape(client):
    owner, did, token = await _live_request(client, "gp-page@example.com", day="2026-11-28")
    await _sql(update(Diary).where(Diary.id == uuid.UUID(did)).values(subject_name="Zorbaquin"))
    r = await client.get(f"/v1/public/{token}")
    assert r.status_code == 200, r.text
    assert r.json() == {
        "kind": "photo_request",
        "photo_request": {"day": "2026-11-28", "shared_by": "Mum"},
    }
    for leak in ("Shared", "Zorbaquin", "gp-page@example.com"):
        assert leak not in r.text


async def test_public_page_photo_request_without_display_name(client):
    _, _, token = await _live_request(client, "gp-page2@example.com")
    await _sql(update(User).where(User.email == "gp-page2@example.com").values(display_name=None))
    r = await client.get(f"/v1/public/{token}")
    assert r.json()["photo_request"]["shared_by"] is None
    assert "gp-page2" not in r.text


async def test_party_page_photos_open_flag(client, monkeypatch):
    _, _, _, token = await _live_party(
        client, "gp-flag@example.com", party_date="2026-12-14", start="14:00:00"
    )
    monkeypatch.setattr(NOW, lambda: datetime(2026, 12, 14, 13, 59, tzinfo=UTC))
    assert (await client.get(f"/v1/public/{token}")).json()["party"]["photos_open"] is False
    monkeypatch.setattr(NOW, lambda: datetime(2026, 12, 14, 14, 0, tzinfo=UTC))
    assert (await client.get(f"/v1/public/{token}")).json()["party"]["photos_open"] is True


# ---------------------------------------------------------------------------
# Memory bounds
# ---------------------------------------------------------------------------


async def test_reencode_lock_single_flight(client, objects, monkeypatch):
    import app.workers.guest_photos as worker
    from app.core.dependencies import get_redis

    _, did, token = await _live_request(client, "gp-lock@example.com")
    gid = (await _upload(client, token, await _sender(client, token))).json()["id"]
    calls = []
    real = worker.reencode_guest_photo
    monkeypatch.setattr(worker, "reencode_guest_photo", lambda *a: calls.append(1) or real(*a))
    r = get_redis()
    assert await r.set(REENCODE_LOCK, "another-worker", nx=True, px=120_000)
    try:
        with pytest.raises(worker.ReencodeBusy):
            await _process(gid)
        assert calls == []
        assert (await _rows(GuestPhoto))[0].status == "processing"
        assert await r.get(REENCODE_LOCK) == "another-worker"  # never released by a non-owner
    finally:
        await r.delete(REENCODE_LOCK)
    await _process(gid)
    assert calls == [1]
    assert await r.get(REENCODE_LOCK) is None  # released after the decode
    assert (await _rows(GuestPhoto))[0].status == "ready"


async def test_lock_has_a_ttl(client, monkeypatch):
    """A crashed worker cannot hold the lock for ever: it carries a 600 s expiry, long
    enough for a big decode on a swapping NUC (the stuck sweep waits 15 minutes)."""
    import app.workers.guest_photos as worker
    from app.core.dependencies import get_redis

    _, _, token = await _live_request(client, "gp-ttl@example.com")
    gid = (await _upload(client, token, await _sender(client, token))).json()["id"]
    seen = {}
    real = worker.reencode_guest_photo
    loop, redis = asyncio.get_running_loop(), get_redis()

    def spy(*args):  # runs in the executor while the loop waits for it
        seen["ttl"] = asyncio.run_coroutine_threadsafe(redis.pttl(REENCODE_LOCK), loop).result(5)
        return real(*args)

    monkeypatch.setattr(worker, "reencode_guest_photo", spy)
    await _process(gid)
    assert 590_000 < seen["ttl"] <= 600_000


async def test_fourth_concurrent_upload_gets_busy_503(client, objects):
    from app.routers.v1 import public

    assert public.GUEST_UPLOAD_SLOTS._value == 3  # three uploads in memory per process
    _, did, token = await _live_request(client, "gp-503@example.com")
    secrets_ = [await _sender(client, token, name=f"S{i}") for i in range(4)]
    release = asyncio.Event()
    body = _jpeg()

    async def slow_body():
        yield body[:10]
        await release.wait()
        yield body[10:]

    async def post(secret):
        return await client.post(
            f"/v1/public/{token}/photos", content=slow_body(), headers={"X-Photo-Secret": secret}
        )

    held = [asyncio.create_task(post(s)) for s in secrets_[:3]]
    try:
        for _ in range(200):
            if public.GUEST_UPLOAD_SLOTS.locked():
                break
            await asyncio.sleep(0.02)
        assert public.GUEST_UPLOAD_SLOTS.locked()
        r = await client.post(
            f"/v1/public/{token}/photos", content=_jpeg(), headers={"X-Photo-Secret": secrets_[3]}
        )
        assert r.status_code == 503
        assert _err(r) == "busy"
        assert r.headers["retry-after"] == "5"
    finally:
        release.set()
        done = await asyncio.gather(*held)
    assert [d.status_code for d in done] == [201] * 3
    assert not public.GUEST_UPLOAD_SLOTS.locked()
    await _upload(client, token, secrets_[3])


@pytest.fixture
def real_limits(monkeypatch):
    """Turn the public limiter back on (the client fixture stubs it) with low limits."""
    from limits import parse

    from app.middleware.rate_limit import public_limiter
    from app.routers.v1 import public

    real_check = type(public_limiter)._check_request_limit.__get__(public_limiter)
    # patch.object, not monkeypatch: it unwinds with the client fixture's own stub in
    # reverse order, while monkeypatch (set up earlier by an autouse fixture) would
    # restore the stub after the client fixture removed it and leak it into other tests.
    with patch.object(public_limiter, "_check_request_limit", new=real_check):
        for fn, low in (
            ("public_photo_upload", "5/hour"),
            ("public_photo_sender_create", "2/hour"),
        ):
            for lim in public_limiter._route_limits[f"{public.__name__}.{fn}"]:
                monkeypatch.setattr(lim, "limit", parse(low))
        public_limiter.reset()
        yield
        public_limiter.reset()


async def test_busy_503_does_not_count_against_upload_limit(client, objects, real_limits):
    from app.routers.v1 import public

    _, did, token = await _live_request(client, "gp-busy-limit@example.com")
    secrets_ = [await _sender(client, token, name=f"S{i}") for i in range(2)]
    release = asyncio.Event()
    body = _jpeg()

    async def slow_body():
        yield body[:10]
        await release.wait()
        yield body[10:]

    # Three slow uploads hold every slot; they use 3 of the 5 uploads the limit allows.
    held = []
    for _ in range(3):
        held.append(
            asyncio.create_task(
                client.post(
                    f"/v1/public/{token}/photos",
                    content=slow_body(),
                    headers={"X-Photo-Secret": secrets_[0]},
                )
            )
        )
    try:
        for _ in range(200):
            if public.GUEST_UPLOAD_SLOTS.locked():
                break
            await asyncio.sleep(0.02)
        assert public.GUEST_UPLOAD_SLOTS.locked()
        for _ in range(5):
            r = await client.post(
                f"/v1/public/{token}/photos",
                content=_jpeg(),
                headers={"X-Photo-Secret": secrets_[1]},
            )
            assert r.status_code == 503, r.text
            assert _err(r) == "busy"
    finally:
        release.set()
        await asyncio.gather(*held, return_exceptions=True)
    assert not public.GUEST_UPLOAD_SLOTS.locked()
    # The five busy 503s were not counted: two uploads are left, then the limit refuses.
    await _upload(client, token, secrets_[1])
    await _upload(client, token, secrets_[1])
    r = await client.post(
        f"/v1/public/{token}/photos", content=_jpeg(), headers={"X-Photo-Secret": secrets_[1]}
    )
    assert r.status_code == 429


async def test_sender_create_is_on_upload_limit(client, real_limits):
    _, _, token = await _live_request(client, "gp-sender-limit@example.com")
    await _sender(client, token, name="A")
    await _sender(client, token, name="B")
    r = await _sender(client, token, name="C", expect=429)
    assert r.status_code == 429


def test_public_photo_routes_rate_limited():
    from limits import parse

    from app.middleware.rate_limit import (
        PUBLIC_READ_LIMIT,
        PUBLIC_UPLOAD_LIMIT,
        PUBLIC_WRITE_LIMIT,
        public_limiter,
    )
    from app.routers.v1 import public

    assert PUBLIC_UPLOAD_LIMIT == "200/hour"  # Andrew, 2026-12-01: a party shares one IP
    want = {
        "public_photo_upload": PUBLIC_UPLOAD_LIMIT,
        "public_photo_sender_create": PUBLIC_UPLOAD_LIMIT,
        "public_photo_delete": PUBLIC_WRITE_LIMIT,
        "public_photo_list": PUBLIC_READ_LIMIT,
        "public_photo_thumb": PUBLIC_READ_LIMIT,
    }
    for fn, limit in want.items():
        assert hasattr(public, fn), fn
        limits = public_limiter._route_limits[f"{public.__name__}.{fn}"]
        assert [lim.limit for lim in limits] == [parse(limit)], fn


# ---------------------------------------------------------------------------
# Encryption
# ---------------------------------------------------------------------------


async def test_hand_over_needs_no_rewrap(client, make_user):
    from app.services.guest_photos import load_guest_image

    _, did, token = await _live_request(client, "gp-hand@example.com")
    gid = (await _upload(client, token, await _sender(client, token))).json()["id"]
    await _process(gid)
    heir = await make_user(email="gp-heir@example.com")
    await _sql(update(Diary).where(Diary.id == uuid.UUID(did)).values(owner_user_id=heir.id))
    gp = (await _rows(GuestPhoto))[0]
    full = await asyncio.get_running_loop().run_in_executor(None, load_guest_image, gp, "full")
    thumb = await asyncio.get_running_loop().run_in_executor(None, load_guest_image, gp, "thumb")
    assert Image.open(BytesIO(full)).size == (32, 24)
    assert Image.open(BytesIO(thumb)).format == "JPEG"
