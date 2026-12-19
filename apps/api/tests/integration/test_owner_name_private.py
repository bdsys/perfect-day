"""Row 125: sharing needs the owner's name, and only an owner sees an email instead of a name."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, update

from app.models import Diary, Invitation, User
from tests.integration.party_helpers import _new_party, _publish
from tests.integration.sharing_helpers import invite, make_shared_diary, register, set_name
from tests.integration.wish_list_helpers import _add_item, _member, _new_list, _owner

pytestmark = pytest.mark.asyncio


async def _post_invite(client, headers, did, email):
    return await client.post(
        f"/v1/diaries/{did}/invitations", json={"email": email}, headers=headers
    )


@pytest.mark.parametrize("name", [None, "   "])
async def test_sharing_waits_for_a_name(client, db_session, name):
    owner, did = await make_shared_diary(client, "on1@example.com", name=name)
    r = await _post_invite(client, owner, did, "g@example.com")
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == {
        "code": "display_name_required",
        "details": {"caller_is_owner": True},
    }
    assert await db_session.scalar(select(func.count()).select_from(Invitation)) == 0

    r = await client.patch("/v1/auth/me", json={"display_name": "Sam"}, headers=owner)
    assert r.status_code == 200, r.text
    assert (await _post_invite(client, owner, did, "g@example.com")).status_code == 201


async def test_what_is_wrong_with_the_invite_comes_before_the_name(client):
    owner, did = await make_shared_diary(client, "on2@example.com", name=None)
    r = await _post_invite(client, owner, did, "on2@example.com")
    assert (r.status_code, r.json()["error"]["message"]) == (422, "cannot_invite_self")


async def test_a_new_link_waits_for_a_name_and_the_old_one_stays(client, db_session):
    owner, did = await make_shared_diary(client, "on3@example.com")
    created = await invite(client, owner, did, "g@example.com")
    await set_name("on3@example.com", None)
    old = datetime.now(UTC) - timedelta(days=1)
    await db_session.execute(update(Invitation).values(expires_at=old))
    await db_session.commit()
    before = await db_session.scalar(select(Invitation.token))
    url = f"/v1/diaries/{did}/invitations/{created['id']}/new-link"
    r = await client.post(url, headers=owner)
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "display_name_required")
    db_session.expire_all()
    assert await db_session.scalar(select(Invitation.token)) == before
    await set_name("on3@example.com", "Sam")
    assert (await client.post(url, headers=owner)).status_code == 200


async def test_members_and_invited_people_never_get_the_owners_email(client, db_session):
    """An owner who shared before a name was asked for, on every page that names them."""
    email = "on4-owner@example.com"
    owner, did = await make_shared_diary(client, email)
    member = await _member(client, owner, did, "on4-m@example.com")
    other = await _member(client, owner, did, "on4-heir@example.com")
    created = await invite(client, owner, did, "on4-new@example.com")
    r = await client.post(
        f"/v1/diaries/{did}/entries",
        json={"entry_date": "2026-12-12", "title": "Swings", "body_markdown": "Park."},
        headers=owner,
    )
    await client.post(f"/v1/entries/{r.json()['id']}/publish", headers=owner)
    await set_name(email, None)
    heir = await db_session.scalar(select(User.id).where(User.email == "on4-heir@example.com"))
    now = datetime.now(UTC)
    await db_session.execute(
        update(User)
        .where(User.email == email)
        .values(deleted_at=now, hard_delete_after=now + timedelta(days=7))
    )
    await db_session.execute(
        update(Diary).where(Diary.id == uuid.UUID(did)).values(handover_to_user_id=heir)
    )
    await db_session.commit()

    for url in ("/v1/diaries", f"/v1/diaries/{did}", "/v1/feed", "/v1/feed/summary"):
        r = await client.get(url, headers=member)
        assert r.status_code == 200, r.text
        assert email not in r.text and "on4-heir@" not in r.text, url
    got = (await client.get(f"/v1/diaries/{did}", headers=member)).json()
    assert got["owner"]["name"] == got["owner_name"] == "Someone"
    assert got["deletion_notice"]["owner_name"] == "Someone"
    assert got["deletion_notice"]["goes_to_name"] == "Someone"
    assert email not in (await client.get("/v1/diaries", headers=other)).text

    await db_session.execute(
        update(User).where(User.email == email).values(deleted_at=None, hard_delete_after=None)
    )
    await db_session.commit()
    invited = await register(client, "on4-new@example.com")
    r = await client.get(f"/v1/invitations/{created['token']}", headers=invited)
    assert r.status_code == 200, r.text
    assert r.json()["owner_name"] == "Someone" and email not in r.text


async def test_gift_and_invitation_names_show_an_email_to_the_owner_only(client):
    owner, did = await _owner(client, "on5-o@example.com", tier="family")
    editor = await _member(client, owner, did, "on5-e@example.com", role="editor")
    guest = await _member(client, owner, did, "on5-g@example.com")

    wl = await _new_list(client, owner, did)
    item = await _add_item(client, owner, wl["id"])
    assert (
        await client.post(f"/v1/wish-lists/{wl['id']}/publish", headers=owner)
    ).status_code == 200
    r = await client.post(f"/v1/wish-list-items/{item['id']}/claim", headers=guest)
    assert r.status_code == 200, r.text
    party = await _new_party(client, owner, did, party_date="2099-12-14")
    await _publish(client, owner, party["id"])
    r = await client.post(
        f"/v1/parties/{party['id']}/rsvp", json={"answer": "yes", "adults": 1}, headers=guest
    )
    assert r.status_code == 200, r.text

    async def names(headers):
        lst = (await client.get(f"/v1/wish-lists/{wl['id']}", headers=headers)).json()
        p = (await client.get(f"/v1/parties/{party['id']}", headers=headers)).json()
        return lst["items"][0]["claims"][0]["name"], p["rsvps"][0]["name"]

    assert await names(owner) == ("on5-g@example.com", "on5-g@example.com")
    assert await names(editor) == ("Someone", "Someone")
    # The same on the answer to a change, which carries the item or the invitation again.
    r = await client.patch(
        f"/v1/wish-list-items/{item['id']}", json={"name": "Lego set"}, headers=editor
    )
    assert r.status_code == 200 and "on5-g@" not in r.text
    r = await client.patch(
        f"/v1/wish-list-items/{item['id']}", json={"many": True}, headers=owner
    )
    assert r.json()["claims"][0]["name"] == "on5-g@example.com"
    claim = f"/v1/wish-list-items/{item['id']}/claim"
    for headers, seen in ((owner, True), (editor, False)):
        for send in (client.post, client.delete):
            r = await send(claim, headers=headers)
            assert r.status_code == 200, r.text
            assert ("on5-g@example.com" in r.text) is seen
    r = await client.patch(f"/v1/parties/{party['id']}", json={"note": "Hi"}, headers=editor)
    assert r.status_code == 200 and "on5-g@" not in r.text
    await set_name("on5-g@example.com", "Auntie")
    assert await names(owner) == await names(editor) == ("Auntie", "Auntie")
