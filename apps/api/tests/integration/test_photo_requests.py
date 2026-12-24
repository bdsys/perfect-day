"""Photo requests ("Ask for photos"): the manager's endpoints, the plan limit, the scrub."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.models import Diary, PhotoRequest, PublicLink
from tests.integration.party_helpers import _member, _owner, _set_display_name
from tests.integration.sharing_helpers import register, set_tier

NOW = "app.routers.v1.photo_requests._now"


def _today() -> str:
    return datetime.now(tz=UTC).date().isoformat()


async def _make(client, headers, did, day=None, expect=201):
    r = await client.post(
        f"/v1/diaries/{did}/photo-requests", json={"day": day or _today()}, headers=headers
    )
    assert r.status_code == expect, r.text
    return r.json()


async def test_owner_makes_request_and_gets_link(client, db_session):
    owner, did = await _owner(client, "pr1@example.com")
    out = await _make(client, owner, did)
    assert out["day"] == _today()
    assert out["link"]["path"] == f"/p/{out['link']['token']}"
    row = (await db_session.execute(select(PhotoRequest))).scalar_one()
    delta = datetime.fromisoformat(out["expires_at"]) - row.created_at
    assert abs(delta - timedelta(days=7)) < timedelta(minutes=1)
    link = (await db_session.execute(select(PublicLink))).scalar_one()
    assert (link.kind, link.target_id) == ("photo_request", row.id)


async def test_future_day_refused_in_diary_timezone(client, monkeypatch):
    owner = await register(client, "pr2@example.com")
    await _set_display_name("pr2@example.com", "Mum")
    r = await client.post(
        "/v1/diaries", json={"name": "D", "timezone": "Pacific/Auckland"}, headers=owner
    )
    did = r.json()["id"]
    await set_tier("pr2@example.com", "plus")
    monkeypatch.setattr(NOW, lambda: datetime(2026, 12, 1, 20, 0, tzinfo=UTC))
    await _make(client, owner, did, "2026-12-02")
    r = await client.post(
        f"/v1/diaries/{did}/photo-requests", json={"day": "2026-12-03"}, headers=owner
    )
    assert r.status_code == 422
    assert r.json()["error"]["message"] == "invalid_day"


async def test_free_has_one_open_request(client):
    owner, did = await _owner(client, "pr3@example.com")
    first = await _make(client, owner, did)
    r = await client.post(
        f"/v1/diaries/{did}/photo-requests", json={"day": _today()}, headers=owner
    )
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "tier_limit"
    assert r.json()["detail"]["details"]["source"] == "photo_request"
    r = await client.delete(f"/v1/photo-requests/{first['id']}", headers=owner)
    assert r.status_code == 204
    await _make(client, owner, did)


async def test_expired_request_frees_slot(client, monkeypatch):
    owner, did = await _owner(client, "pr4@example.com")
    await _make(client, owner, did)
    monkeypatch.setattr(NOW, lambda: datetime.now(tz=UTC) + timedelta(days=8))
    await _make(client, owner, did, (datetime.now(tz=UTC).date() + timedelta(days=8)).isoformat())


@pytest.mark.parametrize(("tier", "cap"), [("plus", 5), ("family", 10)])
async def test_plus_five_family_ten(client, tier, cap):
    owner, did = await _owner(client, f"pr5-{tier}@example.com", tier)
    for _ in range(cap):
        await _make(client, owner, did)
    r = await client.post(
        f"/v1/diaries/{did}/photo-requests", json={"day": _today()}, headers=owner
    )
    assert r.status_code == 403
    d = r.json()["detail"]["details"]
    assert (d["limit"], d["current"]) == (cap, cap)


async def test_viewer_cannot_make_or_list(client):
    owner, did = await _owner(client, "pr6-o@example.com")
    viewer = await _member(client, owner, did, "pr6-v@example.com")
    for method in ("post", "get"):
        kw = {"json": {"day": _today()}} if method == "post" else {}
        r = await getattr(client, method)(f"/v1/diaries/{did}/photo-requests", headers=viewer, **kw)
        assert r.status_code == 403, r.text
        assert r.json()["error"]["message"] == "forbidden"
    made = await _make(client, owner, did)
    r = await client.delete(f"/v1/photo-requests/{made['id']}", headers=viewer)
    assert r.status_code == 403


async def test_editor_makes_request_counts_on_owner_plan(client):
    owner, did = await _owner(client, "pr7-o@example.com", "family")
    await set_tier("pr7-o@example.com", "family")
    editor = await _member(client, owner, did, "pr7-e@example.com", role="editor")
    await set_tier("pr7-e@example.com", "plus")  # the editor's own plan does not matter
    await _make(client, editor, did)
    for _ in range(9):
        await _make(client, owner, did)
    await _make(client, editor, did, expect=403)


async def test_display_name_required(client):
    owner, did = await _owner(client, "pr8@example.com", name=None)
    r = await client.post(
        f"/v1/diaries/{did}/photo-requests", json={"day": _today()}, headers=owner
    )
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "display_name_required"


async def test_read_only_diary_blocks_create(client, db_session):
    owner, did = await _owner(client, "pr9@example.com", "plus")
    r = await client.post("/v1/diaries", json={"name": "Two", "timezone": "UTC"}, headers=owner)
    assert r.status_code == 201, r.text
    await set_tier("pr9@example.com", "free")  # two diaries on Free: the newer is read-only
    newer = r.json()["id"]
    r = await client.post(
        f"/v1/diaries/{newer}/photo-requests", json={"day": _today()}, headers=owner
    )
    assert r.status_code == 403
    assert r.json()["detail"]["details"]["source"] == "diary_read_only"
    await _make(client, owner, did)


async def test_list_shows_only_live_requests(client, db_session):
    owner, did = await _owner(client, "pr10@example.com", "plus")
    live = await _make(client, owner, did)
    soon = await _make(client, owner, did)
    revoked = await _make(client, owner, did)
    expired = await _make(client, owner, did)
    await client.delete(f"/v1/photo-requests/{revoked['id']}", headers=owner)
    await db_session.execute(
        update(PhotoRequest)
        .where(PhotoRequest.id == expired["id"])
        .values(expires_at=datetime.now(tz=UTC) - timedelta(hours=1))
    )
    await db_session.execute(
        update(PhotoRequest)
        .where(PhotoRequest.id == soon["id"])
        .values(expires_at=datetime.now(tz=UTC) + timedelta(days=1))
    )
    await db_session.commit()
    r = await client.get(f"/v1/diaries/{did}/photo-requests", headers=owner)
    assert r.status_code == 200
    assert [p["id"] for p in r.json()] == [soon["id"], live["id"]]  # soonest-expiring first
    assert r.json()[0]["link"]["token"] == soon["link"]["token"]
    # the revoked row stays
    assert (
        await db_session.execute(select(PhotoRequest).where(PhotoRequest.id == revoked["id"]))
    ).scalar_one_or_none() is not None


async def test_hard_delete_diary_scrubs_guest_prefix(client, db_session, s3_client, photos_bucket):
    from app.workers.hard_delete import hard_delete_diary
    from tests.fixtures.factories import make_diary, make_user

    user = await make_user(db_session)
    diary = await make_diary(db_session, owner=user)
    other = await make_diary(db_session, owner=user, name="Other")
    await db_session.commit()
    for i in range(2):
        s3_client.put_object(Bucket=photos_bucket, Key=f"guest/{diary.id}/{i}.enc", Body=b"x")
    s3_client.put_object(Bucket=photos_bucket, Key=f"guest/{other.id}/keep.enc", Body=b"x")

    await hard_delete_diary(diary.id, even_if_not_due=True)

    def keys(prefix):
        r = s3_client.list_objects_v2(Bucket=photos_bucket, Prefix=prefix)
        return [o["Key"] for o in r.get("Contents", [])]

    assert keys(f"guest/{diary.id}/") == []
    assert keys(f"guest/{other.id}/") == [f"guest/{other.id}/keep.enc"]
    assert (
        await db_session.execute(select(Diary).where(Diary.id == diary.id))
    ).scalar_one_or_none() is None
