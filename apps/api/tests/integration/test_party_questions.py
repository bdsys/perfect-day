"""Invitation questions: the parent's endpoints."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select

from app.models import PartyPollAnswer, PartyRsvp
from tests.integration.party_helpers import (
    _member,
    _new_party,
    _owner,
    _publish,
)
from tests.integration.sharing_helpers import set_tier

FAR = "2999-01-01"


def _msg(r) -> str:
    return r.json()["error"]["message"]


async def _ask(
    client, headers, pid, prompt="Pizza or pasta?", kind="one", choices=("Pizza", "Pasta")
):
    return await client.post(
        f"/v1/parties/{pid}/questions",
        json={"prompt": prompt, "kind": kind, "choices": list(choices)},
        headers=headers,
    )


async def _setup(client, email, publish=True, tier="free"):
    owner, did = await _owner(client, email, tier=tier)
    party = await _new_party(client, owner, did, party_date=FAR)
    if publish:
        await _publish(client, owner, party["id"])
    return owner, did, party


async def test_owner_adds_questions_of_each_kind(client):
    owner, did, p = await _setup(client, "pq1-o@example.com")
    r1 = await _ask(client, owner, p["id"])
    assert r1.status_code == 201, r1.text
    r2 = await _ask(client, owner, p["id"], "Who helps?", "many", ("Sam", "Alex", "Jo"))
    assert r2.status_code == 201, r2.text
    r3 = await _ask(client, owner, p["id"], "Allergies?", "text", ())
    assert r3.status_code == 201, r3.text
    qs = r3.json()["questions"]
    assert [q["kind"] for q in qs] == ["one", "many", "text"]
    assert [q["prompt"] for q in qs] == ["Pizza or pasta?", "Who helps?", "Allergies?"]
    assert [c["label"] for c in qs[1]["choices"]] == ["Sam", "Alex", "Jo"]
    assert qs[2]["choices"] == []
    assert all(set(c) == {"id", "label"} for q in qs for c in q["choices"])

    v = await _member(client, owner, did, "pq1-v@example.com")
    got = await client.get(f"/v1/parties/{p['id']}", headers=v)
    assert got.status_code == 200
    assert got.json()["questions"] == qs


async def test_question_rules(client):
    owner, _, p = await _setup(client, "pq2-o@example.com")
    bad = [
        ("Q?", "one", ("Only",)),
        ("Q?", "many", tuple(f"c{i}" for i in range(11))),
        ("Q?", "one", ()),
        ("Q?", "text", ("A", "B")),
        ("   ", "one", ("A", "B")),
        ("x" * 201, "one", ("A", "B")),
        ("Q?", "one", ("Pizza", " pizza ")),
        ("Q?", "one", ("A", "   ")),
        ("Q?", "one", ("A", "b" * 101)),
    ]
    for prompt, kind, choices in bad:
        r = await _ask(client, owner, p["id"], prompt, kind, choices)
        assert r.status_code == 422, (prompt, kind, choices, r.text)
        assert _msg(r) == "invalid_question", r.text
    ok = await _ask(client, owner, p["id"], "x" * 200, "many", tuple(f"c{i}" for i in range(10)))
    assert ok.status_code == 201, ok.text
    assert (await client.get(f"/v1/parties/{p['id']}", headers=owner)).json()["questions"][0][
        "prompt"
    ] == "x" * 200


async def test_eleventh_question_refused(client):
    owner, _, p = await _setup(client, "pq3-o@example.com")
    for i in range(10):
        assert (await _ask(client, owner, p["id"], f"Q{i}?")).status_code == 201
    r = await _ask(client, owner, p["id"], "One more?")
    assert r.status_code == 409
    assert _msg(r) == "too_many_questions"


async def test_viewer_cannot_write_questions(client):
    owner, did, p = await _setup(client, "pq4-o@example.com")
    q = (await _ask(client, owner, p["id"])).json()["questions"][0]
    v = await _member(client, owner, did, "pq4-v@example.com")
    r = await _ask(client, v, p["id"])
    assert (r.status_code, _msg(r)) == (403, "forbidden")
    r = await client.patch(f"/v1/party-questions/{q['id']}", json={"prompt": "x"}, headers=v)
    assert (r.status_code, _msg(r)) == (403, "forbidden")
    r = await client.delete(f"/v1/party-questions/{q['id']}", headers=v)
    assert (r.status_code, _msg(r)) == (403, "forbidden")
    got = (await client.get(f"/v1/parties/{p['id']}", headers=owner)).json()
    assert len(got["questions"]) == 1 and got["questions"][0]["prompt"] == q["prompt"]


async def test_viewer_gets_404_on_a_draft(client):
    owner, did, p = await _setup(client, "pq4b-o@example.com", publish=False)
    v = await _member(client, owner, did, "pq4b-v@example.com")
    r = await _ask(client, v, p["id"])
    assert (r.status_code, _msg(r)) == (404, "not_found")


async def test_missing_question_is_404(client):
    owner, _, _ = await _setup(client, "pq4c-o@example.com")
    missing = uuid.uuid4()
    r = await client.patch(f"/v1/party-questions/{missing}", json={"prompt": "x"}, headers=owner)
    assert (r.status_code, _msg(r)) == (404, "not_found")
    r = await client.delete(f"/v1/party-questions/{missing}", headers=owner)
    assert (r.status_code, _msg(r)) == (404, "not_found")


async def test_read_only_diary_blocks_question_writes(client):
    owner, _ = await _owner(client, "pq5-o@example.com", tier="plus")
    r = await client.post("/v1/diaries", json={"name": "Second", "timezone": "UTC"}, headers=owner)
    second = r.json()["id"]
    party = await _new_party(client, owner, second, party_date=FAR)
    await _publish(client, owner, party["id"])
    q = (await _ask(client, owner, party["id"])).json()["questions"][0]
    await set_tier("pq5-o@example.com", "free")

    calls = [
        ("POST", f"/v1/parties/{party['id']}/questions",
         {"prompt": "Q?", "kind": "text", "choices": []}),
        ("PATCH", f"/v1/party-questions/{q['id']}", {"prompt": "new"}),
        ("DELETE", f"/v1/party-questions/{q['id']}", None),
    ]  # fmt: skip
    for method, url, body in calls:
        r = await client.request(method, url, json=body, headers=owner)
        assert r.status_code == 403, (method, r.text)
        assert r.json()["detail"]["details"]["source"] == "diary_read_only"


async def test_patch_keeps_choice_ids_on_reword(client):
    owner, _, p = await _setup(client, "pq6-o@example.com")
    q = (await _ask(client, owner, p["id"], "Food?", "many", ("Pizza", "Pasta", "Salad"))).json()[
        "questions"
    ][0]
    a, b, c = q["choices"]
    r = await client.patch(
        f"/v1/party-questions/{q['id']}",
        json={
            "prompt": "Dinner?",
            "choices": [
                {"id": c["id"], "label": "Green salad"},
                {"id": a["id"], "label": "Cheese pizza"},
                {"id": b["id"], "label": "Penne"},
                {"label": "Soup"},
            ],
        },
        headers=owner,
    )
    assert r.status_code == 200, r.text
    got = r.json()["questions"][0]
    assert got["prompt"] == "Dinner?"
    assert [x["label"] for x in got["choices"]] == ["Green salad", "Cheese pizza", "Penne", "Soup"]
    assert [x["id"] for x in got["choices"][:3]] == [c["id"], a["id"], b["id"]]
    assert got["choices"][3]["id"] not in {a["id"], b["id"], c["id"]}


async def test_patch_rejects_foreign_choice_id(client):
    owner, _, p = await _setup(client, "pq7-o@example.com")
    q1 = (await _ask(client, owner, p["id"])).json()["questions"][0]
    q2 = (await _ask(client, owner, p["id"], "Other?", "one", ("X", "Y"))).json()["questions"][1]
    r = await client.patch(
        f"/v1/party-questions/{q1['id']}",
        json={
            "choices": [
                {"id": q2["choices"][0]["id"], "label": "X"},
                {"id": q1["choices"][0]["id"], "label": "Pizza"},
            ]
        },
        headers=owner,
    )
    assert (r.status_code, _msg(r)) == (422, "invalid_question")
    # choices on a text question, and a rule break, also give 422
    t = (await _ask(client, owner, p["id"], "Notes?", "text", ())).json()["questions"][2]
    r = await client.patch(
        f"/v1/party-questions/{t['id']}", json={"choices": [{"label": "A"}]}, headers=owner
    )
    assert (r.status_code, _msg(r)) == (422, "invalid_question")
    r = await client.patch(
        f"/v1/party-questions/{q1['id']}", json={"choices": [{"label": "Only"}]}, headers=owner
    )
    assert (r.status_code, _msg(r)) == (422, "invalid_question")
    got = (await client.get(f"/v1/parties/{p['id']}", headers=owner)).json()["questions"][0]
    assert [c["label"] for c in got["choices"]] == ["Pizza", "Pasta"]


async def _answered(client, db_session, owner, p, email):
    """A question with two choices and two guests' answers, inserted with the models."""
    q = (await _ask(client, owner, p["id"])).json()["questions"][0]
    pid = uuid.UUID(p["id"])
    rsvps = [PartyRsvp(party_id=pid, name=n, answer="yes", adults=1) for n in ("Gran", "Sam")]
    db_session.add_all(rsvps)
    await db_session.flush()
    qid = uuid.UUID(q["id"])
    a, b = (uuid.UUID(c["id"]) for c in q["choices"])
    db_session.add_all(
        [
            PartyPollAnswer(rsvp_id=rsvps[0].id, question_id=qid, choice_id=a),
            PartyPollAnswer(rsvp_id=rsvps[1].id, question_id=qid, choice_id=b),
        ]
    )
    await db_session.commit()
    return q, a, b


async def _count(db_session, **where) -> int:
    stmt = select(func.count()).select_from(PartyPollAnswer)
    for k, v in where.items():
        stmt = stmt.where(getattr(PartyPollAnswer, k) == v)
    db_session.expire_all()
    return (await db_session.execute(stmt)).scalar_one()


async def test_delete_choice_removes_its_answers(client, db_session):
    owner, _, p = await _setup(client, "pq8-o@example.com")
    q, a, b = await _answered(client, db_session, owner, p, "pq8")
    r = await client.patch(
        f"/v1/party-questions/{q['id']}",
        json={"choices": [{"id": str(b), "label": "Pasta"}, {"label": "Salad"}]},
        headers=owner,
    )
    assert r.status_code == 200, r.text
    assert await _count(db_session, choice_id=a) == 0
    assert await _count(db_session, choice_id=b) == 1
    got = r.json()["questions"][0]["choices"]
    assert [c["label"] for c in got] == ["Pasta", "Salad"]


async def test_delete_question_removes_its_answers(client, db_session):
    owner, _, p = await _setup(client, "pq9-o@example.com")
    q, a, b = await _answered(client, db_session, owner, p, "pq9")
    keep = (await _ask(client, owner, p["id"], "Other?", "text", ())).json()["questions"][1]
    r = await client.delete(f"/v1/party-questions/{q['id']}", headers=owner)
    assert r.status_code == 204
    assert await _count(db_session, question_id=uuid.UUID(q["id"])) == 0
    assert await _count(db_session) == 0
    got = (await client.get(f"/v1/parties/{p['id']}", headers=owner)).json()
    assert [x["id"] for x in got["questions"]] == [keep["id"]]
    assert len(got["rsvps"]) == 2


async def test_editor_can_write_questions(client):
    owner, did, p = await _setup(client, "pq10-o@example.com", tier="family")
    e = await _member(client, owner, did, "pq10-e@example.com", role="editor")
    r = await _ask(client, e, p["id"])
    assert r.status_code == 201, r.text
