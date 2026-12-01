"""Food notes are deleted 30 days after the party; names and headcounts stay."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select, text

from app.models import PartyRsvp
from app.services.parties import clear_old_food_notes
from tests.integration.party_helpers import _new_party, _owner


async def _setup(client, db_session, email):
    owner, did = await _owner(client, email)
    await db_session.execute(
        text("UPDATE diaries SET timezone='Pacific/Auckland' WHERE id=:i"), {"i": did}
    )
    await db_session.commit()
    p = await _new_party(client, owner, did, party_date="2026-12-14")
    db_session.add(
        PartyRsvp(
            party_id=uuid.UUID(p["id"]),
            name="Gran",
            answer="yes",
            adults=2,
            children=1,
            food_note="Nut allergy",
        )
    )
    await db_session.commit()
    return p


async def _rsvp(db_session, pid):
    db_session.expire_all()
    return (
        await db_session.execute(select(PartyRsvp).where(PartyRsvp.party_id == uuid.UUID(pid)))
    ).scalar_one()


async def test_note_kept_on_day_30_gone_on_day_31(client, db_session):
    p = await _setup(client, db_session, "fn1-o@example.com")
    day30 = datetime(2027, 1, 13, 10, 0, tzinfo=UTC)  # 23:00 on 13 Jan in Auckland (+30 days)
    day31 = datetime(2027, 1, 13, 12, 0, tzinfo=UTC)  # 01:00 on 14 Jan in Auckland
    assert await clear_old_food_notes(db_session, day30) == 0
    await db_session.commit()
    assert (await _rsvp(db_session, p["id"])).food_note == "Nut allergy"
    assert await clear_old_food_notes(db_session, day31) == 1
    await db_session.commit()
    r = await _rsvp(db_session, p["id"])
    assert (r.food_note, r.name, r.adults, r.children, r.answer) == (None, "Gran", 2, 1, "yes")


async def test_sweep_is_idempotent(client, db_session):
    await _setup(client, db_session, "fn2-o@example.com")
    late = datetime(2027, 3, 1, tzinfo=UTC)
    assert await clear_old_food_notes(db_session, late) == 1
    await db_session.commit()
    assert await clear_old_food_notes(db_session, late) == 0
