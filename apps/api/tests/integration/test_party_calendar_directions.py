"""Row 107: an invitation's address (for Get Directions) and its start and end as instants
(for Add to Calendar), on the host's API and the guest's public page."""

from __future__ import annotations

import uuid

from sqlalchemy import update

from app.models import Diary
from tests.integration.party_helpers import _new_party, _owner, _publish, _token_of


async def _sql(stmt) -> None:
    from app.core.database import get_session_factory

    async with get_session_factory()() as s:
        await s.execute(stmt)
        await s.commit()


async def _diary_in(did: str, tz: str) -> None:
    await _sql(update(Diary).where(Diary.id == uuid.UUID(did)).values(timezone=tz))


async def _public(client, token: str) -> dict:
    r = await client.get(f"/v1/public/{token}")
    assert r.status_code == 200, r.text
    return r.json()["party"]


class TestAddress:
    async def test_create_read_change_and_clear(self, client):
        owner, did = await _owner(client, "pcd-a1@example.com")
        party = await _new_party(
            client, owner, did, place="Jump Zone", address="  123 Main St, Seattle, WA  "
        )
        assert party["place"] == "Jump Zone"
        assert party["address"] == "123 Main St, Seattle, WA"
        r = await client.patch(
            f"/v1/parties/{party['id']}", json={"address": "9 Pine Rd"}, headers=owner
        )
        assert r.status_code == 200, r.text
        assert r.json()["address"] == "9 Pine Rd"
        assert r.json()["place"] == "Jump Zone"  # untouched when not sent
        r = await client.patch(f"/v1/parties/{party['id']}", json={"address": "  "}, headers=owner)
        assert r.json()["address"] is None
        r = await client.patch(
            f"/v1/parties/{party['id']}", json={"address": "1 Elm"}, headers=owner
        )
        r = await client.patch(f"/v1/parties/{party['id']}", json={"address": None}, headers=owner)
        assert r.json()["address"] is None

    async def test_an_invitation_made_before_has_no_address(self, client):
        owner, did = await _owner(client, "pcd-a2@example.com")
        party = await _new_party(client, owner, did, place="Grandma's, 4 Oak Ave")
        assert party["address"] is None
        assert party["place"] == "Grandma's, 4 Oak Ave"

    async def test_too_long_is_refused(self, client):
        owner, did = await _owner(client, "pcd-a3@example.com")
        r = await client.post(
            f"/v1/diaries/{did}/parties",
            json={
                "title": "T",
                "party_date": "2026-12-20",
                "start_time": "14:00:00",
                "address": "x" * 301,
            },
            headers=owner,
        )
        assert r.status_code == 422

    async def test_guests_see_it_until_the_party_is_cancelled(self, client):
        owner, did = await _owner(client, "pcd-a4@example.com")
        party = await _new_party(
            client, owner, did, party_date="2030-06-01", place="Jump Zone", address="123 Main St"
        )
        await _publish(client, owner, party["id"])
        token = await _token_of(client, owner, party["id"])
        assert (await _public(client, token))["address"] == "123 Main St"
        r = await client.post(f"/v1/parties/{party['id']}/cancel", headers=owner)
        assert r.status_code == 200, r.text
        public = await _public(client, token)
        assert public["address"] is None
        assert public["place"] is None


class TestInstants:
    async def test_start_and_end_are_the_partys_wall_time_in_the_diarys_zone(self, client):
        owner, did = await _owner(client, "pcd-i1@example.com")
        await _diary_in(did, "America/Los_Angeles")
        party = await _new_party(
            client,
            owner,
            did,
            party_date="2030-12-20",
            start_time="14:00:00",
            end_time="16:30:00",
        )
        await _publish(client, owner, party["id"])
        public = await _public(client, await _token_of(client, owner, party["id"]))
        # 2 pm Pacific in winter is 22:00 UTC; the end crosses into the next UTC day.
        assert public["starts_at"] == "2030-12-20T22:00:00Z"
        assert public["ends_at"] == "2030-12-21T00:30:00Z"
        # The wall times guests read on the page are unchanged.
        assert public["start_time"] == "14:00:00"

    async def test_summer_time_is_taken_into_account(self, client):
        owner, did = await _owner(client, "pcd-i2@example.com")
        await _diary_in(did, "America/Los_Angeles")
        party = await _new_party(client, owner, did, party_date="2030-07-04", start_time="10:00:00")
        await _publish(client, owner, party["id"])
        public = await _public(client, await _token_of(client, owner, party["id"]))
        assert public["starts_at"] == "2030-07-04T17:00:00Z"
        assert public["ends_at"] is None

    async def test_a_utc_diary(self, client):
        owner, did = await _owner(client, "pcd-i3@example.com")
        await _diary_in(did, "UTC")
        party = await _new_party(
            client, owner, did, party_date="2030-03-01", start_time="09:15:00", end_time="10:00:00"
        )
        await _publish(client, owner, party["id"])
        public = await _public(client, await _token_of(client, owner, party["id"]))
        assert public["starts_at"] == "2030-03-01T09:15:00Z"
        assert public["ends_at"] == "2030-03-01T10:00:00Z"
