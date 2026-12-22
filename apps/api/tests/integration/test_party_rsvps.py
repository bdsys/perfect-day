"""Invitations: RSVPs in the app, the parent's view and "Coming up"."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Diary, Party, PartyRsvp, User
from app.services.parties import RsvpIn, upsert_rsvp
from tests.integration.dates import days_from_today
from tests.integration.party_helpers import (
    _member,
    _new_list,
    _new_party,
    _owner,
    _publish,
    _set_display_name,
)

FAR = "2999-01-01"


def _err(r) -> str:
    assert r.json()["error"]["code"] == "http_error", r.text
    return r.json()["error"]["message"]


async def _open_party(client, email, tier="free", **extra):
    owner, did = await _owner(client, email, tier=tier, name="Mum")
    party = await _new_party(client, owner, did, party_date=FAR, **extra)
    await _publish(client, owner, party["id"])
    return owner, did, party


async def _rsvp(client, headers, pid, **body):
    body.setdefault("answer", "yes")
    body.setdefault("adults", 1)
    return await client.post(f"/v1/parties/{pid}/rsvp", json=body, headers=headers)


async def test_viewer_rsvps_signed_in_without_a_name(client):
    owner, did, p = await _open_party(client, "pr1-o@example.com")
    v = await _member(client, owner, did, "pr1-v@example.com")
    await _set_display_name("pr1-v@example.com", "Auntie")
    r = await _rsvp(client, v, p["id"], adults=2, children=1, food_note="No nuts")
    assert r.status_code == 200, r.text
    mine = r.json()["my_rsvp"]
    assert (mine["answer"], mine["adults"], mine["children"]) == ("yes", 2, 1)
    assert mine["signed_in"] is True and mine["food_note"] == "No nuts"
    assert r.json()["coming"] == 3 and r.json()["shared_by"] == "Mum"
    got = (await client.get(f"/v1/parties/{p['id']}", headers=owner)).json()
    assert len(got["rsvps"]) == 1
    assert got["rsvps"][0]["name"] == "Auntie"
    assert got["rsvps"][0]["signed_in"] is True


async def test_rsvp_again_changes_not_duplicates(client, db_session):
    owner, did, p = await _open_party(client, "pr2-o@example.com")
    v = await _member(client, owner, did, "pr2-v@example.com")
    assert (await _rsvp(client, v, p["id"], answer="maybe", adults=1)).status_code == 200
    r = await _rsvp(client, v, p["id"], answer="yes", adults=2)
    assert r.status_code == 200
    assert r.json()["my_rsvp"]["answer"] == "yes" and r.json()["coming"] == 2
    n = (await db_session.execute(select(func.count()).select_from(PartyRsvp))).scalar_one()
    assert n == 1


async def test_guest_never_sees_other_answers(client):
    owner, did, p = await _open_party(client, "pr3-o@example.com")
    v1 = await _member(client, owner, did, "pr3-v1@example.com")
    v2 = await _member(client, owner, did, "pr3-v2@example.com")
    await _rsvp(client, v1, p["id"], food_note="Vegan")
    await _rsvp(client, v2, p["id"], food_note="Gluten free")
    got = (await client.get(f"/v1/parties/{p['id']}", headers=v1)).json()
    assert got["rsvps"] is None and got["link"] is None
    assert got["my_rsvp"]["food_note"] == "Vegan"
    assert "Gluten" not in str(got)


async def test_manager_sees_all_with_food_notes_and_removes_one(client):
    owner, did, p = await _open_party(client, "pr4-o@example.com", tier="family")
    v = await _member(client, owner, did, "pr4-v@example.com")
    ed = await _member(client, owner, did, "pr4-e@example.com", role="editor")
    await _rsvp(client, v, p["id"], food_note="Vegan")
    got = (await client.get(f"/v1/parties/{p['id']}", headers=ed)).json()
    assert [x["food_note"] for x in got["rsvps"]] == ["Vegan"]
    assert "secret" not in str(got)
    rid = got["rsvps"][0]["id"]
    assert (await client.delete(f"/v1/party-rsvps/{rid}", headers=v)).status_code == 403
    assert (await client.delete(f"/v1/party-rsvps/{rid}", headers=ed)).status_code == 204
    after = (await client.get(f"/v1/parties/{p['id']}", headers=owner)).json()
    assert after["rsvps"] == [] and after["coming"] == 0
    r = await client.delete(f"/v1/party-rsvps/{rid}", headers=owner)
    assert r.status_code == 404 and _err(r) == "rsvp_not_found"


async def test_coming_counts_yes_adults_plus_children(client):
    owner, did, p = await _open_party(client, "pr5-o@example.com")
    for i, (ans, a, c) in enumerate([("yes", 2, 1), ("maybe", 1, 0), ("no", 1, 1)]):
        m = await _member(client, owner, did, f"pr5-v{i}@example.com")
        assert (
            await _rsvp(client, m, p["id"], answer=ans, adults=a, children=c)
        ).status_code == 200
    got = (await client.get(f"/v1/parties/{p['id']}", headers=owner)).json()
    assert got["coming"] == 3


async def test_yes_needs_one_person_and_caps(client):
    owner, did, p = await _open_party(client, "pr6-o@example.com")
    v = await _member(client, owner, did, "pr6-v@example.com")
    for bad in (
        {"answer": "yes", "adults": 0, "children": 0},
        {"answer": "yes", "adults": 21},
        {"answer": "no", "children": 21},
        {"answer": "yes", "adults": -1},
        {"answer": "yes", "adults": 1, "food_note": "x" * 501},
    ):
        r = await client.post(f"/v1/parties/{p['id']}/rsvp", json=bad, headers=v)
        assert r.status_code == 422, (bad, r.text)
        assert _err(r) == "invalid_rsvp"
    ok = await _rsvp(client, v, p["id"], answer="no", adults=0, children=0)
    assert ok.status_code == 200


async def test_rsvp_closed_after_party_day_and_when_cancelled(client, db_engine, db_session):
    owner, did = await _owner(client, "pr7-o@example.com")
    await db_session.execute(
        text("UPDATE diaries SET timezone='Pacific/Auckland' WHERE id=:i"), {"i": did}
    )
    await db_session.commit()
    p = await _new_party(client, owner, did, party_date="2026-12-14")
    await _publish(client, owner, p["id"])
    pid = uuid.UUID(p["id"])
    on_day = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)  # 23:00 on the 14th in Auckland
    next_day = datetime(2026, 12, 14, 11, 30, tzinfo=UTC)  # 00:30 on the 15th, UTC still the 14th
    async with AsyncSession(db_engine, expire_on_commit=False) as s:
        diary = await s.get(Diary, uuid.UUID(did))
        user = (await s.execute(select(User).where(User.email == "pr7-o@example.com"))).scalar_one()
        party = await s.get(Party, pid)
        body = RsvpIn(answer="yes", adults=1)
        rsvp, _ = await upsert_rsvp(s, party, diary, body, user=user, now=on_day)
        await s.commit()
        with pytest.raises(HTTPException) as e:
            await upsert_rsvp(s, party, diary, body, user=user, now=next_day)
        assert e.value.status_code == 409 and e.value.detail == "rsvp_closed"
        await s.rollback()
    # Move the party ahead of the real clock, so only the cancel can close it below.
    await db_session.execute(
        text("UPDATE parties SET party_date=:d WHERE id=:i"),
        {"d": date.fromisoformat(days_from_today(3, "Pacific/Auckland")), "i": pid},
    )
    await db_session.commit()
    r = await _rsvp(client, owner, p["id"])
    assert r.status_code == 200, r.text
    # Cancelled closes it too, and the caller's own delete still works afterwards.
    assert (await client.post(f"/v1/parties/{p['id']}/cancel", headers=owner)).status_code == 200
    r = await _rsvp(client, owner, p["id"])
    assert r.status_code == 409 and _err(r) == "rsvp_closed"
    assert (await client.delete(f"/v1/parties/{p['id']}/rsvp", headers=owner)).status_code == 204
    r = await client.delete(f"/v1/parties/{p['id']}/rsvp", headers=owner)
    assert r.status_code == 404 and _err(r) == "rsvp_not_found"


async def test_rsvp_cap_100_concurrent(client, db_engine, db_session):
    owner, did, p = await _open_party(client, "pr8-o@example.com")
    pid = uuid.UUID(p["id"])
    db_session.add_all(
        [PartyRsvp(party_id=pid, name=f"G{i}", answer="yes", adults=1) for i in range(99)]
    )
    await db_session.commit()

    async def one(name):
        async with AsyncSession(db_engine) as s:
            try:
                diary = await s.get(Diary, uuid.UUID(did))
                party = await s.get(Party, pid)
                await upsert_rsvp(s, party, diary, RsvpIn(answer="yes", adults=1, name=name))
                await s.commit()
                return "ok"
            except HTTPException as e:
                await s.rollback()
                return e.detail

    assert sorted(await asyncio.gather(one("A"), one("B"))) == ["ok", "party_full"]
    n = (
        await db_session.execute(
            select(func.count()).select_from(PartyRsvp).where(PartyRsvp.party_id == pid)
        )
    ).scalar_one()
    assert n == 100


async def test_rsvp_allowed_on_read_only_diary(client):
    from tests.integration.sharing_helpers import set_tier

    owner, _ = await _owner(client, "pr9-o@example.com", tier="plus")
    r = await client.post("/v1/diaries", json={"name": "Second", "timezone": "UTC"}, headers=owner)
    assert r.status_code == 201, r.text
    second = r.json()["id"]
    v = await _member(client, owner, second, "pr9-v@example.com")
    p = await _new_party(client, owner, second, party_date=FAR)
    await _publish(client, owner, p["id"])
    await set_tier("pr9-o@example.com", "free")  # the second diary is now read-only
    r = await client.patch(f"/v1/parties/{p['id']}", json={"title": "z"}, headers=owner)
    assert r.status_code == 403  # confirms it is read-only
    r = await _rsvp(client, v, p["id"])
    assert r.status_code == 200, r.text
    rid = r.json()["my_rsvp"]["id"]
    assert (await client.delete(f"/v1/party-rsvps/{rid}", headers=owner)).status_code == 204
    assert (await _rsvp(client, v, p["id"])).status_code == 200
    assert (await client.delete(f"/v1/parties/{p['id']}/rsvp", headers=v)).status_code == 204


async def test_coming_up_lists_parties_and_marks_cancelled(client):
    owner, did = await _owner(client, "pr10-o@example.com", tier="plus")
    v = await _member(client, owner, did, "pr10-v@example.com")
    today = datetime.now(tz=UTC).date()
    mk = {}
    for title, delta in [("Soon", 3), ("Edge", 42), ("Far", 43), ("Cancelled", 10), ("Draft", 2)]:
        mk[title] = await _new_party(
            client, owner, did, title, party_date=(today + timedelta(days=delta)).isoformat()
        )
        if title != "Draft":
            await _publish(client, owner, mk[title]["id"])
    await client.post(f"/v1/parties/{mk['Cancelled']['id']}/cancel", headers=owner)
    wl = await _new_list(
        client, owner, did, "Gifts", list_date=(today + timedelta(days=5)).isoformat()
    )
    await client.post(f"/v1/wish-lists/{wl['id']}/publish", headers=owner)
    for h in (owner, v):
        r = await client.get(f"/v1/diaries/{did}/coming-up", headers=h)
        assert r.status_code == 200, r.text
        parties = r.json()["parties"]
        assert [(x["title"], x["cancelled"]) for x in parties] == [
            ("Soon", False),
            ("Cancelled", True),
            ("Edge", False),
        ]
        assert set(parties[0]) >= {"id", "diary_id", "party_date", "start_time", "status"}
        assert [w["title"] for w in r.json()["wish_lists"]] == ["Gifts"]


async def test_account_deletion_removes_signed_in_rsvps(client, db_session):
    from app.workers.hard_delete import hard_delete_user
    from tests.fixtures.factories import mark_due_for_hard_delete

    owner, did, p = await _open_party(client, "pr11-o@example.com")
    v = await _member(client, owner, did, "pr11-v@example.com")
    assert (await _rsvp(client, v, p["id"])).status_code == 200
    db_session.add(PartyRsvp(party_id=uuid.UUID(p["id"]), name="Gran", answer="no"))
    await db_session.commit()
    user = (
        await db_session.execute(select(User).where(User.email == "pr11-v@example.com"))
    ).scalar_one()
    await client.delete("/v1/auth/account", headers=v)
    await mark_due_for_hard_delete(db_session, user)
    await hard_delete_user(user.id)
    db_session.expire_all()
    rows = (await db_session.execute(select(PartyRsvp))).scalars().all()
    assert [r.name for r in rows] == ["Gran"]


async def test_rsvp_on_draft_and_not_member(client):
    owner, did = await _owner(client, "pr12-o@example.com")
    d = await _new_party(client, owner, did, party_date=FAR)
    v = await _member(client, owner, did, "pr12-v@example.com")
    assert (await _rsvp(client, v, d["id"])).status_code == 404
    r = await _rsvp(client, owner, d["id"])
    assert r.status_code == 409 and _err(r) == "party_not_published"
