"""Poll answers ride on the RSVP."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Diary, Party, PartyPollAnswer, User
from app.services.parties import RsvpIn, upsert_rsvp
from tests.integration.party_helpers import _member, _new_party, _owner, _publish

FAR = "2999-01-01"


def _msg(r) -> str:
    return r.json()["error"]["message"]


async def _ask(client, headers, pid, prompt, kind, choices=()):
    r = await client.post(
        f"/v1/parties/{pid}/questions",
        json={"prompt": prompt, "kind": kind, "choices": list(choices)},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    return r.json()["questions"][-1]


async def _setup(client, email, tier="free"):
    owner, did = await _owner(client, email, tier=tier)
    party = await _new_party(client, owner, did, party_date=FAR)
    await _publish(client, owner, party["id"])
    q_one = await _ask(client, owner, party["id"], "Pizza or pasta?", "one", ("Pizza", "Pasta"))
    q_many = await _ask(client, owner, party["id"], "Who helps?", "many", ("Sam", "Alex", "Jo"))
    q_text = await _ask(client, owner, party["id"], "Allergies?", "text")
    viewer = await _member(client, owner, did, email.replace("-o@", "-v@"))
    return owner, did, party, viewer, (q_one, q_many, q_text)


def _ids(q):
    return [c["id"] for c in q["choices"]]


async def _rsvp(client, headers, pid, **body):
    body.setdefault("answer", "yes")
    body.setdefault("adults", 1)
    return await client.post(f"/v1/parties/{pid}/rsvp", json=body, headers=headers)


async def _count(db_session) -> int:
    return (
        await db_session.execute(select(func.count()).select_from(PartyPollAnswer))
    ).scalar_one()


async def test_member_answers_with_rsvp(client):
    owner, _, p, v, (q1, q2, q3) = await _setup(client, "ppa1-o@example.com")
    poll = [
        {"question_id": q1["id"], "choice_ids": [_ids(q1)[1]]},
        {"question_id": q2["id"], "choice_ids": [_ids(q2)[0], _ids(q2)[2]]},
        {"question_id": q3["id"], "text": "  none  "},
    ]
    r = await _rsvp(client, v, p["id"], poll=poll)
    assert r.status_code == 200, r.text
    expect = [
        {"question_id": q1["id"], "choice_ids": [_ids(q1)[1]], "text": None},
        {"question_id": q2["id"], "choice_ids": [_ids(q2)[0], _ids(q2)[2]], "text": None},
        {"question_id": q3["id"], "choice_ids": [], "text": "none"},
    ]
    assert r.json()["my_rsvp"]["poll"] == expect
    assert r.json()["rsvps"] is None
    got = (await client.get(f"/v1/parties/{p['id']}", headers=owner)).json()
    assert [x["poll"] for x in got["rsvps"]] == [expect]
    # Answering again replaces, including with the same choices.
    r = await _rsvp(client, v, p["id"], poll=poll[:1])
    assert r.json()["my_rsvp"]["poll"] == expect[:1]


async def test_blank_answers_store_nothing(client, db_session):
    _, _, p, v, (q1, q2, q3) = await _setup(client, "ppa2-o@example.com")
    r = await _rsvp(
        client,
        v,
        p["id"],
        poll=[
            {"question_id": q1["id"], "choice_ids": []},
            {"question_id": q2["id"]},
            {"question_id": q3["id"], "text": "   "},
        ],
    )
    assert r.status_code == 200, r.text
    assert r.json()["my_rsvp"]["poll"] == []
    assert await _count(db_session) == 0


async def test_rsvp_without_poll_keeps_answers(client):
    _, _, p, v, (q1, _, _) = await _setup(client, "ppa3-o@example.com")
    poll = [{"question_id": q1["id"], "choice_ids": [_ids(q1)[0]]}]
    await _rsvp(client, v, p["id"], poll=poll)
    r = await _rsvp(client, v, p["id"], adults=3)
    assert r.status_code == 200, r.text
    assert r.json()["my_rsvp"]["adults"] == 3
    assert r.json()["my_rsvp"]["poll"] == [
        {"question_id": q1["id"], "choice_ids": [_ids(q1)[0]], "text": None}
    ]
    # An explicit empty list is a replace, not a keep.
    r = await _rsvp(client, v, p["id"], poll=[])
    assert r.json()["my_rsvp"]["poll"] == []


async def test_answer_no_clears_poll(client, db_session):
    _, _, p, v, (q1, _, q3) = await _setup(client, "ppa4-o@example.com")
    await _rsvp(client, v, p["id"], poll=[{"question_id": q3["id"], "text": "x"}])
    r = await _rsvp(
        client,
        v,
        p["id"],
        answer="no",
        adults=0,
        poll=[{"question_id": q1["id"], "choice_ids": [_ids(q1)[0]]}],
    )
    assert r.status_code == 200, r.text
    assert r.json()["my_rsvp"]["answer"] == "no"
    assert r.json()["my_rsvp"]["poll"] == []
    assert await _count(db_session) == 0


async def test_forged_poll_answers_rejected_nothing_saved(client, db_session):
    owner, did, p, v, (q1, q2, q3) = await _setup(client, "ppa5-o@example.com", "plus")
    other = await _new_party(client, owner, did, party_date=FAR)
    await _publish(client, owner, other["id"])
    foreign = await _ask(client, owner, other["id"], "Other?", "one", ("A", "B"))
    good = [{"question_id": q1["id"], "choice_ids": [_ids(q1)[0]]}]
    first = await _rsvp(client, v, p["id"], adults=1, food_note="keep", poll=good)
    assert first.status_code == 200
    before = first.json()["my_rsvp"]
    cases = {
        "choice of another question": [{"question_id": q1["id"], "choice_ids": [_ids(q2)[0]]}],
        "another party's question": [
            {"question_id": foreign["id"], "choice_ids": [_ids(foreign)[0]]}
        ],
        "another party's choice": [{"question_id": q1["id"], "choice_ids": [_ids(foreign)[0]]}],
        "two on one": [{"question_id": q1["id"], "choice_ids": _ids(q1)}],
        "text on many": [{"question_id": q2["id"], "text": "hi"}],
        "choices on text": [{"question_id": q3["id"], "choice_ids": [_ids(q1)[0]]}],
        "long text": [{"question_id": q3["id"], "text": "x" * 501}],
        "duplicated question": [
            {"question_id": q1["id"], "choice_ids": [_ids(q1)[0]]},
            {"question_id": q1["id"], "choice_ids": [_ids(q1)[1]]},
        ],
        "duplicated choice": [{"question_id": q2["id"], "choice_ids": [_ids(q2)[0]] * 2}],
    }
    for name, poll in cases.items():
        r = await _rsvp(
            client, v, p["id"], answer="maybe", adults=7, food_note="changed", poll=poll
        )
        assert (r.status_code, _msg(r)) == (422, "invalid_poll"), (name, r.text)
        after = (await client.get(f"/v1/parties/{p['id']}", headers=v)).json()["my_rsvp"]
        assert after == before, name
    assert await _count(db_session) == 1


async def test_answer_to_deleted_choice_is_invalid(client):
    owner, _, p, v, (_, q2, _) = await _setup(client, "ppa6-o@example.com")
    sam, alex, jo = _ids(q2)
    r = await client.patch(
        f"/v1/party-questions/{q2['id']}",
        json={"choices": [{"id": alex, "label": "Alex"}, {"id": jo, "label": "Jo"}]},
        headers=owner,
    )
    assert r.status_code == 200, r.text
    r = await _rsvp(client, v, p["id"], poll=[{"question_id": q2["id"], "choice_ids": [sam]}])
    assert (r.status_code, _msg(r)) == (422, "invalid_poll")


async def test_answers_close_with_rsvps(client, db_engine):
    owner, did, p, v, (q1, _, _) = await _setup(client, "ppa7-o@example.com")
    pid = uuid.UUID(p["id"])
    async with AsyncSession(db_engine, expire_on_commit=False) as s:
        diary = await s.get(Diary, uuid.UUID(did))
        user = (
            await s.execute(select(User).where(User.email == "ppa7-v@example.com"))
        ).scalar_one()
        party = await s.get(Party, pid)
        body = RsvpIn.model_validate(
            {
                "answer": "yes",
                "adults": 1,
                "poll": [{"question_id": q1["id"], "choice_ids": [_ids(q1)[0]]}],
            }
        )
        late = datetime(3000, 1, 2, 12, 0, tzinfo=UTC)
        with pytest.raises(HTTPException) as e:
            await upsert_rsvp(s, party, diary, body, user=user, now=late)
        assert e.value.status_code == 409 and e.value.detail == "rsvp_closed"
        await s.rollback()
