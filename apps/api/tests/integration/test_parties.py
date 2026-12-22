"""Invitations (parties): the owner's and editors' endpoints, and what viewers see."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import select

from app.models import Diary, Party
from app.services.parties import coming_count, ensure_party_allowed, rsvp_open
from app.services.public_links import resolve_link
from tests.integration.dates import days_from_today
from tests.integration.party_helpers import (
    _member,
    _new_list,
    _new_party,
    _owner,
    _publish,
    _set_display_name,
    _token_of,
)
from tests.integration.sharing_helpers import set_tier


async def _dead(db_session, token) -> bool:
    db_session.expire_all()
    try:
        await resolve_link(db_session, token)
    except HTTPException as e:
        return e.status_code == 404 and e.detail == "link_inactive"
    return False


async def test_owner_creates_party_viewer_sees_published_only(client):
    owner, did = await _owner(client, "pt1-o@example.com")
    viewer = await _member(client, owner, did, "pt1-v@example.com")
    r = await client.post(
        f"/v1/diaries/{did}/parties",
        # After `_new_party`'s default (today + 3), so the published one lists first.
        json={"title": "Draft", "party_date": days_from_today(10), "start_time": "10:00:00"},
        headers=owner,
    )
    assert r.status_code == 201, r.text
    draft = r.json()
    assert draft["status"] == "draft"
    assert draft["cancelled"] is False
    assert draft["coming"] == 0
    assert draft["rsvps"] == []
    assert draft["link"] is None
    assert draft["shared_by"] == "Mum"
    await set_tier("pt1-o@example.com", "plus")
    pub = await _new_party(client, owner, did, "Published", place="The park", note="Bring a hat")
    out = await _publish(client, owner, pub["id"])
    assert out["status"] == "published"
    assert out["link"]["path"] == f"/p/{out['link']['token']}"

    r = await client.get(f"/v1/diaries/{did}/parties", headers=owner)
    assert {p["id"] for p in r.json()} == {draft["id"], pub["id"]}
    assert r.json()[0]["id"] == pub["id"]  # by party_date
    r = await client.get(f"/v1/diaries/{did}/parties", headers=viewer)
    assert [p["id"] for p in r.json()] == [pub["id"]]

    assert (await client.get(f"/v1/parties/{draft['id']}", headers=viewer)).status_code == 404
    r = await client.get(f"/v1/parties/{pub['id']}", headers=viewer)
    assert r.status_code == 200
    body = r.json()
    assert body["place"] == "The park"
    assert body["rsvps"] is None
    assert body["link"] is None
    assert body["my_rsvp"] is None
    assert body["shared_by"] == "Mum"  # every member gets it (controller ruling)


async def test_viewer_cannot_create_edit_publish_cancel(client):
    owner, did = await _owner(client, "pt2-o@example.com")
    viewer = await _member(client, owner, did, "pt2-v@example.com")
    party = await _new_party(client, owner, did)
    await _publish(client, owner, party["id"])
    pid = party["id"]
    calls = [
        (
            "POST",
            f"/v1/diaries/{did}/parties",
            {"title": "t", "party_date": "2026-12-14", "start_time": "10:00"},
        ),
        ("PATCH", f"/v1/parties/{pid}", {"title": "new"}),
        ("DELETE", f"/v1/parties/{pid}", None),
        ("POST", f"/v1/parties/{pid}/publish", None),
        ("POST", f"/v1/parties/{pid}/unpublish", None),
        ("POST", f"/v1/parties/{pid}/cancel", None),
        ("POST", f"/v1/parties/{pid}/uncancel", None),
        ("POST", f"/v1/parties/{pid}/link/off", None),
        ("POST", f"/v1/parties/{pid}/link/new", None),
    ]
    for method, url, body in calls:
        r = await client.request(method, url, json=body, headers=viewer)
        assert r.status_code in (403, 404), (method, url, r.status_code)
    r = await client.get(f"/v1/parties/{pid}", headers=owner)
    assert r.json()["status"] == "published"
    assert r.json()["title"] == party["title"]


async def test_end_time_must_follow_start(client):
    owner, did = await _owner(client, "pt3-o@example.com", tier="plus")
    base = {"title": "T", "party_date": "2026-12-14", "start_time": "14:00:00"}
    for end in ("14:00:00", "13:00:00"):
        r = await client.post(
            f"/v1/diaries/{did}/parties", json={**base, "end_time": end}, headers=owner
        )
        assert r.status_code == 422, r.text
        assert r.json()["error"]["message"] == "invalid_times"
    r = await client.post(f"/v1/diaries/{did}/parties", json=base, headers=owner)
    assert r.status_code == 201
    assert r.json()["end_time"] is None
    pid = r.json()["id"]
    r = await client.patch(f"/v1/parties/{pid}", json={"end_time": "16:00:00"}, headers=owner)
    assert r.status_code == 200
    assert r.json()["end_time"] == "16:00:00"
    r = await client.patch(f"/v1/parties/{pid}", json={"start_time": "17:00:00"}, headers=owner)
    assert r.status_code == 422
    assert r.json()["error"]["message"] == "invalid_times"
    r = await client.patch(f"/v1/parties/{pid}", json={"end_time": None}, headers=owner)
    assert r.status_code == 200
    assert r.json()["end_time"] is None


async def test_attach_wish_list_rules(client):
    owner, did = await _owner(client, "pt4-o@example.com", tier="plus")
    r = await client.post("/v1/diaries", json={"name": "Second", "timezone": "UTC"}, headers=owner)
    other = r.json()["id"]
    party = await _new_party(client, owner, did)
    pid = party["id"]

    foreign = await _new_list(client, owner, other)
    await client.post(f"/v1/wish-lists/{foreign['id']}/publish", headers=owner)
    r = await client.patch(
        f"/v1/parties/{pid}", json={"wish_list_id": foreign["id"]}, headers=owner
    )
    assert r.status_code == 422
    assert r.json()["error"]["message"] == "wish_list_not_in_diary"

    draft = await _new_list(client, owner, did, "Draft list")
    r = await client.patch(f"/v1/parties/{pid}", json={"wish_list_id": draft["id"]}, headers=owner)
    assert r.status_code == 409
    assert r.json()["error"]["message"] == "wish_list_not_published"

    wl = await _new_list(client, owner, did, "Real list")
    await client.post(f"/v1/wish-lists/{wl['id']}/publish", headers=owner)
    r = await client.patch(f"/v1/parties/{pid}", json={"no_gifts": True}, headers=owner)
    assert r.json()["no_gifts"] is True
    r = await client.patch(f"/v1/parties/{pid}", json={"wish_list_id": wl["id"]}, headers=owner)
    assert r.status_code == 200, r.text
    assert r.json()["wish_list"] == {"id": wl["id"], "title": "Real list"}
    assert r.json()["no_gifts"] is False
    r = await client.patch(f"/v1/parties/{pid}", json={"no_gifts": True}, headers=owner)
    assert r.json()["wish_list"] is None
    assert r.json()["no_gifts"] is True
    r = await client.patch(
        f"/v1/parties/{pid}", json={"no_gifts": True, "wish_list_id": wl["id"]}, headers=owner
    )
    assert r.status_code == 422

    r = await client.patch(f"/v1/parties/{pid}", json={"wish_list_id": wl["id"]}, headers=owner)
    assert r.json()["wish_list"]["id"] == wl["id"]
    r = await client.delete(f"/v1/wish-lists/{wl['id']}", headers=owner)
    assert r.status_code == 204
    r = await client.get(f"/v1/parties/{pid}", headers=owner)
    assert r.json()["wish_list"] is None


async def test_viewer_sees_wish_list_only_when_published(client):
    owner, did = await _owner(client, "pt4b-o@example.com", tier="plus")
    viewer = await _member(client, owner, did, "pt4b-v@example.com")
    wl = await _new_list(client, owner, did, "Gifts")
    await client.post(f"/v1/wish-lists/{wl['id']}/publish", headers=owner)
    party = await _new_party(client, owner, did, wish_list_id=wl["id"])
    await _publish(client, owner, party["id"])
    r = await client.get(f"/v1/parties/{party['id']}", headers=viewer)
    assert r.json()["wish_list"]["title"] == "Gifts"
    await client.post(f"/v1/wish-lists/{wl['id']}/unpublish", headers=owner)
    r = await client.get(f"/v1/parties/{party['id']}", headers=viewer)
    assert r.json()["wish_list"] is None


async def test_publish_needs_owner_display_name(client):
    owner, did = await _owner(client, "pt5-o@example.com", tier="family")
    editor = await _member(client, owner, did, "pt5-e@example.com", "editor")
    await _set_display_name("pt5-o@example.com", "   ")
    party = await _new_party(client, owner, did)

    r = await client.post(f"/v1/parties/{party['id']}/publish", headers=owner)
    assert r.status_code == 409
    assert r.json() == {
        "detail": {"code": "display_name_required", "details": {"caller_is_owner": True}}
    }
    r = await client.post(f"/v1/parties/{party['id']}/publish", headers=editor)
    assert r.status_code == 409
    assert r.json()["detail"]["details"] == {"caller_is_owner": False}
    r = await client.get(f"/v1/parties/{party['id']}", headers=owner)
    assert r.json()["status"] == "draft"

    await _set_display_name("pt5-o@example.com", "Mum")
    r = await client.post(f"/v1/parties/{party['id']}/publish", headers=editor)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "published"


async def test_publish_gives_link_new_link_kills_old(client, db_session):
    owner, did = await _owner(client, "pt6-o@example.com")
    party = await _new_party(client, owner, did)
    r = await client.post(f"/v1/parties/{party['id']}/link/new", headers=owner)
    assert r.status_code == 409
    assert r.json()["error"]["message"] == "party_not_published"

    first = (await _publish(client, owner, party["id"]))["link"]["token"]
    assert not await _dead(db_session, first)
    again = (await _publish(client, owner, party["id"]))["link"]["token"]
    assert again == first  # a second publish keeps the link
    r = await client.post(f"/v1/parties/{party['id']}/link/new", headers=owner)
    assert r.status_code == 200
    second = r.json()["link"]["token"]
    assert second != first
    assert await _dead(db_session, first)
    assert not await _dead(db_session, second)

    r = await client.post(f"/v1/parties/{party['id']}/link/off", headers=owner)
    assert r.json()["link"] is None
    assert await _dead(db_session, second)


async def test_unpublish_then_publish_gives_fresh_token(client, db_session):
    owner, did = await _owner(client, "pt7-o@example.com")
    party = await _new_party(client, owner, did)
    first = (await _publish(client, owner, party["id"]))["link"]["token"]
    r = await client.post(f"/v1/parties/{party['id']}/unpublish", headers=owner)
    assert r.json()["status"] == "draft"
    assert r.json()["link"] is None
    assert await _dead(db_session, first)
    second = (await _publish(client, owner, party["id"]))["link"]["token"]
    assert second != first
    assert await _dead(db_session, first)
    assert not await _dead(db_session, second)


async def test_cancel_and_uncancel(client):
    owner, did = await _owner(client, "pt8-o@example.com", tier="plus")
    r = await client.post("/v1/diaries", json={"name": "Second", "timezone": "UTC"}, headers=owner)
    second = r.json()["id"]
    party = await _new_party(client, owner, second, party_date="2999-01-01")
    await _publish(client, owner, party["id"])
    pid = party["id"]
    r = await client.post(f"/v1/parties/{pid}/cancel", headers=owner)
    assert r.status_code == 200
    assert r.json()["cancelled"] is True
    assert r.json()["rsvp_open"] is False
    r = await client.post(f"/v1/parties/{pid}/uncancel", headers=owner)
    assert r.json()["cancelled"] is False
    assert r.json()["rsvp_open"] is True

    await set_tier("pt8-o@example.com", "free")  # the second diary is now read-only
    r = await client.post(f"/v1/parties/{pid}/cancel", headers=owner)
    assert r.status_code == 200, r.text
    assert r.json()["cancelled"] is True
    r = await client.post(f"/v1/parties/{pid}/uncancel", headers=owner)
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "tier_limit"
    assert r.json()["detail"]["details"]["source"] == "diary_read_only"


async def test_read_only_diary_blocks_create_edit_publish(client):
    owner, did = await _owner(client, "pt9-o@example.com", tier="plus")
    r = await client.post("/v1/diaries", json={"name": "Second", "timezone": "UTC"}, headers=owner)
    second = r.json()["id"]
    party = await _new_party(client, owner, second)
    published = await _new_party(client, owner, second, "Pub")
    await _publish(client, owner, published["id"])
    await set_tier("pt9-o@example.com", "free")

    blocked = [
        (
            "POST",
            f"/v1/diaries/{second}/parties",
            {"title": "t", "party_date": "2026-12-14", "start_time": "10:00"},
        ),
        ("PATCH", f"/v1/parties/{party['id']}", {"title": "new"}),
        ("POST", f"/v1/parties/{party['id']}/publish", None),
        ("POST", f"/v1/parties/{published['id']}/link/new", None),
        ("POST", f"/v1/parties/{published['id']}/uncancel", None),
    ]
    for method, url, body in blocked:
        r = await client.request(method, url, json=body, headers=owner)
        assert r.status_code == 403, (method, url, r.status_code, r.text)
        assert r.json()["detail"]["code"] == "tier_limit"
        assert r.json()["detail"]["details"]["source"] == "diary_read_only"

    assert (await client.get(f"/v1/parties/{party['id']}", headers=owner)).status_code == 200
    assert (
        await client.post(f"/v1/parties/{published['id']}/link/off", headers=owner)
    ).status_code == 200
    assert (
        await client.post(f"/v1/parties/{published['id']}/unpublish", headers=owner)
    ).status_code == 200
    assert (await client.delete(f"/v1/parties/{published['id']}", headers=owner)).status_code == 204


async def test_delete_removes_party_and_link(client, db_session):
    owner, did = await _owner(client, "pt10-o@example.com")
    party = await _new_party(client, owner, did)
    token = await _token_of(client, owner, (await _publish(client, owner, party["id"]))["id"])
    assert (await client.delete(f"/v1/parties/{party['id']}", headers=owner)).status_code == 204
    assert (await client.get(f"/v1/parties/{party['id']}", headers=owner)).status_code == 404
    assert await _dead(db_session, token)


async def test_free_one_party_a_month(client):
    owner, did = await _owner(client, "pt11-o@example.com", tier="free")
    first = await _new_party(client, owner, did)
    r = await client.post(
        f"/v1/diaries/{did}/parties",
        json={"title": "Two", "party_date": "2026-12-14", "start_time": "10:00:00"},
        headers=owner,
    )
    assert r.status_code == 403, r.text
    d = r.json()["detail"]
    assert d["code"] == "tier_limit"
    assert d["details"]["source"] == "party"
    assert d["details"]["limit"] == 1
    assert d["details"]["current"] == 1
    assert d["details"]["required_tier"] == "plus"
    assert "resets_on" in d["details"]

    # Deleting the first frees the slot (call 8).
    assert (await client.delete(f"/v1/parties/{first['id']}", headers=owner)).status_code == 204
    await _new_party(client, owner, did, "Again")

    await set_tier("pt11-o@example.com", "plus")
    for i in range(3):
        await _new_party(client, owner, did, f"Plus {i}")


async def test_editor_create_counts_against_free_owner(client, db_session):
    owner, did = await _owner(client, "pt12-o@example.com", tier="family")
    editor = await _member(client, owner, did, "pt12-e@example.com", "editor")
    await _new_party(client, editor, did, "By the editor")
    # The owner drops to Free; the editor row stays but acts as a viewer, so the
    # owner's own count is what the limit reads.
    await set_tier("pt12-o@example.com", "free")
    r = await client.post(
        f"/v1/diaries/{did}/parties",
        json={"title": "Two", "party_date": "2026-12-14", "start_time": "10:00:00"},
        headers=owner,
    )
    assert r.status_code == 403
    assert r.json()["detail"]["details"]["source"] == "party"
    assert r.json()["detail"]["details"]["current"] == 1


async def test_free_month_edge_uses_owner_timezone(client, db_session):
    email = "pt13-o@example.com"
    owner, did = await _owner(client, email, tier="free")
    await client.patch(
        f"/v1/diaries/{did}", json={"timezone": "America/Los_Angeles"}, headers=owner
    )
    diary = (await db_session.execute(select(Diary).where(Diary.id == uuid.UUID(did)))).scalar_one()
    assert diary.timezone == "America/Los_Angeles"
    # 30 Nov 23:30 in Los Angeles is 1 Dec 07:30 UTC.
    made = datetime(2026, 12, 1, 7, 30, tzinfo=UTC)
    db_session.add(
        Party(
            diary_id=diary.id,
            title="Late November",
            party_date=datetime(2026, 12, 14).date(),
            start_time=datetime(2026, 1, 1, 10).time(),
            created_at=made,
        )
    )
    await db_session.commit()
    db_session.expire_all()
    diary = (await db_session.execute(select(Diary).where(Diary.id == uuid.UUID(did)))).scalar_one()

    # Still November in Los Angeles: the party counts, so the next is refused.
    try:
        await ensure_party_allowed(db_session, diary, now=made)
    except HTTPException as e:
        assert e.status_code == 403
        assert e.detail["details"]["source"] == "party"
        assert e.detail["details"]["resets_on"] == "2026-12-01"
    else:
        raise AssertionError("expected a tier_limit")
    await db_session.rollback()
    diary = (await db_session.execute(select(Diary).where(Diary.id == uuid.UUID(did)))).scalar_one()
    # 1 Dec 00:30 Los Angeles (08:30 UTC): a new month, the slot is free.
    await ensure_party_allowed(db_session, diary, now=datetime(2026, 12, 1, 8, 30, tzinfo=UTC))
    await db_session.rollback()


async def test_rsvp_open_and_coming_count_helpers(client, db_session):
    owner, did = await _owner(client, "pt14-o@example.com", tier="plus")
    party = await _new_party(client, owner, did, party_date="2026-12-14")  # the clock is passed in
    row = (
        await db_session.execute(select(Party).where(Party.id == uuid.UUID(party["id"])))
    ).scalar_one()
    # Pacific/Auckland is UTC+13 in December: 13 Dec 12:00 UTC is already 14 Dec 01:00 there.
    open_now = datetime(2026, 12, 13, 10, 59, tzinfo=UTC)  # 13 Dec 23:59 Auckland
    assert rsvp_open(row, "Pacific/Auckland", open_now) is True
    assert rsvp_open(row, "Pacific/Auckland", datetime(2026, 12, 14, 10, 59, tzinfo=UTC)) is True
    assert rsvp_open(row, "Pacific/Auckland", datetime(2026, 12, 14, 11, 0, tzinfo=UTC)) is False
    row.cancelled_at = datetime.now(tz=UTC)
    assert rsvp_open(row, "Pacific/Auckland", open_now) is False
    row.cancelled_at = None
    await db_session.refresh(row, attribute_names=["rsvps"])
    assert coming_count(row) == 0
    await db_session.rollback()
