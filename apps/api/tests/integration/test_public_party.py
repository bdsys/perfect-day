"""The public invitation API: open, answer, change and delete with nothing but links."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.models import Diary, Party, PartyRsvp, User, WishList
from tests.integration.party_helpers import (
    _add_item,
    _new_list,
    _new_party,
    _owner,
    _publish,
    _set_display_name,
    _token_of,
)

PARTY_KEYS = {
    "title",
    "party_date",
    "start_time",
    "end_time",
    "starts_at",
    "ends_at",
    "place",
    "address",
    "note",
    "rsvp_by",
    "no_gifts",
    "cancelled",
    "rsvp_open",
    "photos_open",
    "shared_by",
    "coming",
    "wish_list",
    "questions",
}


def _soon() -> str:
    return (datetime.now(tz=UTC).date() + timedelta(days=3)).isoformat()


def _err(r) -> str:
    return r.json()["error"]["message"]


async def _sql(stmt) -> None:
    from app.core.database import get_session_factory

    async with get_session_factory()() as s:
        await s.execute(stmt)
        await s.commit()


async def _live(client, email, **extra):
    owner, did = await _owner(client, email, name="Mum")
    extra.setdefault("party_date", _soon())
    party = await _new_party(client, owner, did, **extra)
    await _publish(client, owner, party["id"])
    return owner, did, party, await _token_of(client, owner, party["id"])


async def _published_list(client, owner, did, *items):
    wl = await _new_list(client, owner, did)
    made = [await _add_item(client, owner, wl["id"], **i) for i in items]
    r = await client.post(f"/v1/wish-lists/{wl['id']}/publish", headers=owner)
    assert r.status_code == 200, r.text
    return wl, made


async def _attach(client, owner, pid, wl) -> None:
    r = await client.patch(f"/v1/parties/{pid}", json={"wish_list_id": wl["id"]}, headers=owner)
    assert r.status_code == 200, r.text


async def test_public_party_shows_only_page_fields(client):
    owner, did = await _owner(client, "pp1-o@example.com", name="Mum")
    await _sql(update(Diary).where(Diary.id == uuid.UUID(did)).values(subject_name="Zorbaquin"))
    party = await _new_party(client, owner, did, party_date=_soon(), place="The park", note="Hi")
    await _publish(client, owner, party["id"])
    token = await _token_of(client, owner, party["id"])
    r = await client.post(
        f"/v1/public/{token}/rsvps",
        json={
            "name": "Sam's mum",
            "answer": "yes",
            "adults": 2,
            "children": 1,
            "food_note": "nuts",
        },
    )
    assert r.status_code == 201, r.text
    r = await client.get(f"/v1/public/{token}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kind"] == "party"
    assert set(body["party"]) == PARTY_KEYS
    assert body["party"]["coming"] == 3
    assert body["party"]["shared_by"] == "Mum"
    assert body["party"]["rsvp_open"] is True
    for leak in ("Zorbaquin", "pp1-o@example.com", "Sam", "nuts", "secret", "Shared"):
        assert leak not in r.text
    assert (await client.get(f"/v1/public/{token}", headers=owner)).json() == body


@pytest.mark.parametrize(
    "state",
    ["draft", "unpublished", "link_off", "new_link", "diary_deleted", "owner_blocked", "expired"],
)
async def test_public_party_dead_states(client, state):
    email = f"pp2-{state}@example.com"
    owner, did, party, token = await _live(client, email)
    pid = party["id"]
    r = await client.post(f"/v1/public/{token}/rsvps", json={"name": "Gran", "answer": "no"})
    secret = r.json()["secret"]
    if state == "draft":
        await _sql(update(Party).where(Party.id == uuid.UUID(pid)).values(status="draft"))
    elif state == "unpublished":
        assert (await client.post(f"/v1/parties/{pid}/unpublish", headers=owner)).status_code == 200
    elif state == "link_off":
        assert (await client.post(f"/v1/parties/{pid}/link/off", headers=owner)).status_code == 200
    elif state == "new_link":
        assert (await client.post(f"/v1/parties/{pid}/link/new", headers=owner)).status_code == 200
    elif state == "diary_deleted":
        await _sql(
            update(Diary).where(Diary.id == uuid.UUID(did)).values(deleted_at=datetime.now(tz=UTC))
        )
    elif state == "owner_blocked":
        await _sql(update(User).where(User.email == email).values(deleted_at=datetime.now(tz=UTC)))
    else:
        old = datetime.now(tz=UTC).date() - timedelta(days=8)
        await _sql(update(Party).where(Party.id == uuid.UUID(pid)).values(party_date=old))
    h = {"X-Rsvp-Secret": secret}
    responses = [
        await client.get(f"/v1/public/{token}"),
        await client.post(f"/v1/public/{token}/rsvps", json={"name": "X", "answer": "no"}),
        await client.get(f"/v1/public/{token}/rsvp", headers=h),
        await client.post(f"/v1/public/{token}/rsvp", json={"answer": "no"}, headers=h),
        await client.delete(f"/v1/public/{token}/rsvp", headers=h),
    ]
    for r in responses:
        assert r.status_code == 404, r.text
        assert _err(r) == "link_inactive"


async def test_cancelled_party_page_hides_details(client):
    owner, did, party, token = await _live(client, "pp3-o@example.com", place="The park", note="Hi")
    wl, _ = await _published_list(client, owner, did, {"name": "Lego"})
    await _attach(client, owner, party["id"], wl)
    await client.post(f"/v1/public/{token}/rsvps", json={"name": "A", "answer": "yes", "adults": 1})
    p = (await client.get(f"/v1/public/{token}")).json()["party"]
    assert p["place"] == "The park" and p["wish_list"] is not None and p["coming"] == 1
    assert (
        await client.post(f"/v1/parties/{party['id']}/cancel", headers=owner)
    ).status_code == 200
    r = await client.get(f"/v1/public/{token}")
    assert r.status_code == 200, r.text
    p = r.json()["party"]
    assert p["cancelled"] is True and p["rsvp_open"] is False
    assert p["place"] is None and p["note"] is None
    assert p["wish_list"] is None and p["coming"] is None
    assert p["title"] == party["title"]
    assert "The park" not in r.text and "Lego" not in r.text


async def test_guest_rsvp_create_read_change_delete(client):
    _, _, _, token = await _live(client, "pp4-o@example.com")
    r = await client.post(
        f"/v1/public/{token}/rsvps",
        json={"name": "Sam", "answer": "yes", "adults": 1, "children": 2, "food_note": "no nuts"},
    )
    assert r.status_code == 201, r.text
    assert set(r.json()) == {"rsvp_id", "secret"}
    secret = r.json()["secret"]
    h = {"X-Rsvp-Secret": secret}
    r = await client.get(f"/v1/public/{token}/rsvp", headers=h)
    assert r.status_code == 200, r.text
    assert r.json() == {
        "name": "Sam",
        "answer": "yes",
        "adults": 1,
        "children": 2,
        "food_note": "no nuts",
        "poll": [],
    }
    r = await client.post(
        f"/v1/public/{token}/rsvp", json={"answer": "maybe", "adults": 1}, headers=h
    )
    assert r.status_code == 200, r.text
    assert r.json()["answer"] == "maybe" and r.json()["name"] == "Sam"
    assert (await client.get(f"/v1/public/{token}")).json()["party"]["coming"] == 0
    assert (await client.get(f"/v1/public/{token}/rsvp", headers=h)).json()["answer"] == "maybe"
    assert (await client.delete(f"/v1/public/{token}/rsvp", headers=h)).status_code == 204
    r = await client.get(f"/v1/public/{token}/rsvp", headers=h)
    assert r.status_code == 404 and _err(r) == "rsvp_not_found"
    assert (await client.delete(f"/v1/public/{token}/rsvp", headers=h)).status_code == 404


async def test_guest_rsvp_missing_or_wrong_secret(client):
    _, _, _, token = await _live(client, "pp5-o@example.com")
    for h in ({}, {"X-Rsvp-Secret": "nope"}):
        for r in (
            await client.get(f"/v1/public/{token}/rsvp", headers=h),
            await client.post(f"/v1/public/{token}/rsvp", json={"answer": "no"}, headers=h),
            await client.delete(f"/v1/public/{token}/rsvp", headers=h),
        ):
            assert r.status_code == 404, r.text
            assert _err(r) == "rsvp_not_found"


async def test_rsvp_closed_blocks_change_but_not_delete(client):
    _, _, party, token = await _live(client, "pp5c-o@example.com")
    r = await client.post(f"/v1/public/{token}/rsvps", json={"name": "Sam", "answer": "no"})
    h = {"X-Rsvp-Secret": r.json()["secret"]}
    yesterday = datetime.now(tz=UTC).date() - timedelta(days=1)
    await _sql(update(Party).where(Party.id == uuid.UUID(party["id"])).values(party_date=yesterday))
    p = (await client.get(f"/v1/public/{token}")).json()["party"]
    assert p["rsvp_open"] is False
    r = await client.post(f"/v1/public/{token}/rsvps", json={"name": "Jo", "answer": "no"})
    assert r.status_code == 409 and _err(r) == "rsvp_closed"
    r = await client.post(f"/v1/public/{token}/rsvp", json={"answer": "maybe"}, headers=h)
    assert r.status_code == 409 and _err(r) == "rsvp_closed"
    assert (await client.delete(f"/v1/public/{token}/rsvp", headers=h)).status_code == 204


async def test_secret_only_works_on_its_own_party(client):
    _, _, _, token_a = await _live(client, "pp6-a@example.com")
    _, _, _, token_b = await _live(client, "pp6-b@example.com")
    r = await client.post(f"/v1/public/{token_a}/rsvps", json={"name": "Sam", "answer": "no"})
    h = {"X-Rsvp-Secret": r.json()["secret"]}
    for r in (
        await client.get(f"/v1/public/{token_b}/rsvp", headers=h),
        await client.post(f"/v1/public/{token_b}/rsvp", json={"answer": "no"}, headers=h),
        await client.delete(f"/v1/public/{token_b}/rsvp", headers=h),
    ):
        assert r.status_code == 404, r.text
        assert _err(r) == "rsvp_not_found"
    assert (await client.get(f"/v1/public/{token_a}/rsvp", headers=h)).status_code == 200


async def test_secret_not_accepted_in_query_or_path(client):
    _, _, _, token = await _live(client, "pp7-o@example.com")
    r = await client.post(f"/v1/public/{token}/rsvps", json={"name": "Sam", "answer": "no"})
    secret = r.json()["secret"]
    r = await client.get(f"/v1/public/{token}/rsvp?secret={secret}")
    assert r.status_code == 404 and secret not in r.text
    for verb in (client.get, client.delete):
        r = await verb(f"/v1/public/{token}/rsvp/{secret}")
        assert r.status_code in (404, 405), r.text
        assert "Sam" not in r.text
    r = await client.delete(f"/v1/public/{token}/rsvp?secret={secret}")
    assert r.status_code == 404


async def test_public_rsvp_name_required_and_trimmed(client, db_session):
    _, _, party, token = await _live(client, "pp8-o@example.com")
    for name in ("", "   ", "x" * 61):
        r = await client.post(f"/v1/public/{token}/rsvps", json={"name": name, "answer": "no"})
        assert r.status_code == 422 and _err(r) == "invalid_name", r.text
    r = await client.post(f"/v1/public/{token}/rsvps", json={"answer": "no"})
    assert r.status_code == 422 and _err(r) == "invalid_name"
    r = await client.post(
        f"/v1/public/{token}/rsvps", json={"name": "  Sam's mum  ", "answer": "no"}
    )
    assert r.status_code == 201, r.text
    rows = (
        await db_session.execute(
            select(PartyRsvp.name).where(PartyRsvp.party_id == uuid.UUID(party["id"]))
        )
    ).all()
    assert [n for (n,) in rows] == ["Sam's mum"]
    r = await client.post(f"/v1/public/{token}/rsvps", json={"name": "A", "answer": "yes"})
    assert r.status_code == 422 and _err(r) == "invalid_rsvp"


async def test_claim_through_party_token(client):
    owner, did, party, token = await _live(client, "pp9-o@example.com")
    wl, (item,) = await _published_list(client, owner, did, {"name": "Lego"})
    await _attach(client, owner, party["id"], wl)
    page = (await client.get(f"/v1/public/{token}")).json()["party"]["wish_list"]
    assert page["title"] == wl["title"] and page["shared_by"] == "Mum"
    assert page["items"][0]["taken"] is False
    r = await client.post(f"/v1/public/{token}/items/{item['id']}/claims", json={"name": "Gran"})
    assert r.status_code == 201, r.text
    page = (await client.get(f"/v1/public/{token}")).json()["party"]["wish_list"]
    assert page["items"][0]["taken"] is True and page["items"][0]["claim_count"] == 1
    c = r.json()
    r = await client.delete(
        f"/v1/public/{token}/claims/{c['claim_id']}", headers={"X-Claim-Secret": c["secret"]}
    )
    assert r.status_code == 204, r.text


@pytest.mark.parametrize("how", ["list_unpublished", "party_cancelled", "not_attached"])
async def test_claim_through_party_token_dead_when_list_unpublished_or_party_cancelled(client, how):
    owner, did, party, token = await _live(client, f"pp10-{how}@example.com")
    wl, (item,) = await _published_list(client, owner, did, {"name": "Lego"})
    if how != "not_attached":
        await _attach(client, owner, party["id"], wl)
    if how == "list_unpublished":
        await _sql(
            update(WishList).where(WishList.id == uuid.UUID(wl["id"])).values(status="draft")
        )
    elif how == "party_cancelled":
        await client.post(f"/v1/parties/{party['id']}/cancel", headers=owner)
    r = await client.post(f"/v1/public/{token}/items/{item['id']}/claims", json={"name": "Gran"})
    assert r.status_code == 404 and _err(r) == "link_inactive", r.text
    r = await client.delete(
        f"/v1/public/{token}/claims/{uuid.uuid4()}", headers={"X-Claim-Secret": "x"}
    )
    assert r.status_code == 404 and _err(r) == "link_inactive"
    if how == "list_unpublished":
        assert (await client.get(f"/v1/public/{token}")).json()["party"]["wish_list"] is None


async def test_wish_list_token_still_works(client):
    owner, did = await _owner(client, "pp11-o@example.com", name="Mum")
    wl, _ = await _published_list(client, owner, did, {"name": "Lego"})
    token = (await client.get(f"/v1/wish-lists/{wl['id']}", headers=owner)).json()["link"]["token"]
    r = await client.get(f"/v1/public/{token}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"kind", "wish_list"} and body["kind"] == "wish_list"
    assert set(body["wish_list"]) == {"title", "list_date", "pasted_list_url", "shared_by", "items"}
    assert set(body["wish_list"]["items"][0]) == {
        "id",
        "name",
        "url",
        "note",
        "many",
        "taken",
        "claim_count",
    }
    # A wish-list token has no RSVP routes.
    r = await client.post(f"/v1/public/{token}/rsvps", json={"name": "S", "answer": "no"})
    assert r.status_code == 404 and _err(r) == "link_inactive"
    assert _set_display_name  # re-exported helper kept for symmetry


async def test_party_link_live_on_plus_7_dead_on_plus_8_in_auckland(client, monkeypatch):
    """At 22:00 UTC on 5 Dec it is already 6 Dec 11:00 in Auckland: the diary's date rules."""
    from app.services import public_links

    owner, did, party, token = await _live(client, "pp12-o@example.com")
    await _sql(update(Diary).where(Diary.id == uuid.UUID(did)).values(timezone="Pacific/Auckland"))
    frozen = datetime(2026, 12, 5, 22, 0, tzinfo=UTC)

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return frozen.astimezone(tz) if tz else frozen

    monkeypatch.setattr(public_links, "datetime", FrozenDatetime)
    monkeypatch.setattr("app.routers.v1.public._now", lambda: frozen)  # the router's clock
    pid = uuid.UUID(party["id"])
    # Auckland date is 6 Dec: 29 Nov is +7 (live); 28 Nov is +8 (dead). A UTC reading
    # (5 Dec) would call 28 Nov +7 and keep it live.
    await _sql(update(Party).where(Party.id == pid).values(party_date=date(2026, 11, 29)))
    assert (await client.get(f"/v1/public/{token}")).status_code == 200
    await _sql(update(Party).where(Party.id == pid).values(party_date=date(2026, 11, 28)))
    r = await client.get(f"/v1/public/{token}")
    assert r.status_code == 404 and _err(r) == "link_inactive"


async def _ask(client, owner, pid, prompt, kind, choices=()):
    r = await client.post(
        f"/v1/parties/{pid}/questions",
        json={"prompt": prompt, "kind": kind, "choices": list(choices)},
        headers=owner,
    )
    assert r.status_code == 201, r.text
    return r.json()["questions"][-1]


async def test_public_page_shows_questions_not_answers(client):
    owner, _, party, token = await _live(client, "pp-q1-o@example.com")
    q1 = await _ask(client, owner, party["id"], "Pizza or pasta?", "one", ("Pizza", "Pasta"))
    q2 = await _ask(client, owner, party["id"], "Allergies?", "text")
    r = await client.post(
        f"/v1/public/{token}/rsvps",
        json={
            "name": "Zelda Guest",
            "answer": "yes",
            "adults": 1,
            "poll": [
                {"question_id": q1["id"], "choice_ids": [q1["choices"][0]["id"]]},
                {"question_id": q2["id"], "text": "Kiwi-fruit-secret"},
            ],
        },
    )
    assert r.status_code == 201, r.text
    page = await client.get(f"/v1/public/{token}")
    assert page.status_code == 200
    qs = page.json()["party"]["questions"]
    assert [q["prompt"] for q in qs] == ["Pizza or pasta?", "Allergies?"]
    assert [c["label"] for c in qs[0]["choices"]] == ["Pizza", "Pasta"]
    for leak in ("Zelda", "Kiwi-fruit-secret", '"poll"', '"rsvps"', '"count"'):
        assert leak not in page.text


async def test_public_rsvp_with_poll_and_change_through_secret(client):
    owner, _, party, token = await _live(client, "pp-q2-o@example.com")
    q1 = await _ask(client, owner, party["id"], "Pizza or pasta?", "one", ("Pizza", "Pasta"))
    q2 = await _ask(client, owner, party["id"], "Allergies?", "text")
    pizza, pasta = (c["id"] for c in q1["choices"])
    r = await client.post(
        f"/v1/public/{token}/rsvps",
        json={
            "name": "Sam",
            "answer": "yes",
            "adults": 1,
            "poll": [
                {"question_id": q1["id"], "choice_ids": [pizza]},
                {"question_id": q2["id"], "text": " nuts "},
            ],
        },
    )
    assert r.status_code == 201, r.text
    h = {"X-Rsvp-Secret": r.json()["secret"]}
    got = (await client.get(f"/v1/public/{token}/rsvp", headers=h)).json()
    assert got["poll"] == [
        {"question_id": q1["id"], "choice_ids": [pizza], "text": None},
        {"question_id": q2["id"], "choice_ids": [], "text": "nuts"},
    ]
    other = await client.post(
        f"/v1/public/{token}/rsvps",
        json={
            "name": "Alex",
            "answer": "yes",
            "adults": 1,
            "poll": [{"question_id": q1["id"], "choice_ids": [pasta]}],
        },
    )
    oh = {"X-Rsvp-Secret": other.json()["secret"]}
    # Change through the secret: the response and a later read show the new answers.
    r = await client.post(
        f"/v1/public/{token}/rsvp",
        json={
            "answer": "yes",
            "adults": 2,
            "poll": [{"question_id": q1["id"], "choice_ids": [pasta]}],
        },
        headers=h,
    )
    assert r.status_code == 200, r.text
    expect = [{"question_id": q1["id"], "choice_ids": [pasta], "text": None}]
    assert r.json()["poll"] == expect
    assert (await client.get(f"/v1/public/{token}/rsvp", headers=h)).json()["poll"] == expect
    # Another guest's secret sees only its own.
    assert (await client.get(f"/v1/public/{token}/rsvp", headers=oh)).json()["poll"] == expect
    assert "nuts" not in (await client.get(f"/v1/public/{token}/rsvp", headers=oh)).text
    # A body past the public bounds is refused before any rule runs.
    r = await client.post(
        f"/v1/public/{token}/rsvp",
        json={
            "answer": "yes",
            "adults": 1,
            "poll": [{"question_id": q2["id"], "text": "x" * 2001}],
        },
        headers=h,
    )
    assert r.status_code == 422


async def test_public_read_after_choice_deleted(client):
    owner, _, party, token = await _live(client, "pp-q3-o@example.com")
    q = await _ask(client, owner, party["id"], "Who helps?", "many", ("Sam", "Alex", "Jo"))
    sam, alex, jo = (c["id"] for c in q["choices"])
    r = await client.post(
        f"/v1/public/{token}/rsvps",
        json={
            "name": "G",
            "answer": "yes",
            "adults": 1,
            "poll": [{"question_id": q["id"], "choice_ids": [sam, alex]}],
        },
    )
    h = {"X-Rsvp-Secret": r.json()["secret"]}
    patch = await client.patch(
        f"/v1/party-questions/{q['id']}",
        json={"choices": [{"id": alex, "label": "Alex"}, {"id": jo, "label": "Jo"}]},
        headers=owner,
    )
    assert patch.status_code == 200, patch.text
    got = await client.get(f"/v1/public/{token}/rsvp", headers=h)
    assert got.status_code == 200, got.text
    assert got.json()["poll"] == [{"question_id": q["id"], "choice_ids": [alex], "text": None}]


async def test_cancelled_party_hides_questions(client):
    owner, _, party, token = await _live(client, "pp-q4-o@example.com")
    await _ask(client, owner, party["id"], "Pizza or pasta?", "one", ("Pizza", "Pasta"))
    assert (await client.get(f"/v1/public/{token}")).json()["party"]["questions"] is not None
    assert (
        await client.post(f"/v1/parties/{party['id']}/cancel", headers=owner)
    ).status_code == 200
    r = await client.get(f"/v1/public/{token}")
    assert r.json()["party"]["questions"] is None
    assert "Pizza" not in r.text


async def test_public_and_viewer_see_no_other_answers(client):
    from tests.integration.party_helpers import _member

    owner, did, party, token = await _live(client, "pp-q5-o@example.com")
    q = await _ask(client, owner, party["id"], "Pizza or pasta?", "one", ("Pizza", "Pasta"))
    pizza, pasta = (c["id"] for c in q["choices"])
    v = await _member(client, owner, did, "pp-q5-v@example.com")
    w = await _member(client, owner, did, "pp-q5-w@example.com")
    for h, pick in ((v, pizza), (w, pasta)):
        r = await client.post(
            f"/v1/parties/{party['id']}/rsvp",
            json={
                "answer": "yes",
                "adults": 1,
                "poll": [{"question_id": q["id"], "choice_ids": [pick]}],
            },
            headers=h,
        )
        assert r.status_code == 200, r.text
    mine = (await client.get(f"/v1/parties/{party['id']}", headers=v)).json()
    assert mine["rsvps"] is None
    assert mine["my_rsvp"]["poll"] == [
        {"question_id": q["id"], "choice_ids": [pizza], "text": None}
    ]
    assert pasta not in str(mine["my_rsvp"])
    pub = await client.get(f"/v1/public/{token}")
    assert '"poll"' not in pub.text
