"""Row 147, release 2: a wish list or an invitation to a friend by name. The bell tells them and
opens the page."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, update

from app.models import FriendSend, Party, WishList
from app.services.friends import make_friends
from tests.fixtures.factories import make_user
from tests.integration.dates import days_from_today
from tests.integration.party_helpers import _new_list, _new_party
from tests.integration.talk_helpers import auth, make_family, share
from tests.integration.test_bell import _bell, _new

KINDS = [("wish-lists", "wish_list"), ("parties", "party")]


@pytest.fixture
async def f(client, db_session):
    family = await make_family(db_session)
    await make_friends(db_session, family.owner.id, family.eve.id)
    await db_session.commit()
    return family


async def page(client, f, path: str, *, publish: bool = True) -> dict:
    make = _new_list if path == "wish-lists" else _new_party
    made = await make(client, auth(f.owner), str(f.diary.id), title="Nora turns 6")
    if publish:
        r = await client.post(f"/v1/{path}/{made['id']}/publish", headers=auth(f.owner))
        assert r.status_code == 200, r.text
        return r.json()
    return made


async def send(client, who, path, page_, friend):
    return await client.post(
        f"/v1/{path}/{page_['id']}/send", json={"user_id": str(friend.id)}, headers=auth(who)
    )


def code(r) -> str:
    return r.json()["error"]["message"]


@pytest.mark.parametrize(("path", "kind"), KINDS)
async def test_the_bell_tells_them_and_opens_the_page(client, db_session, f, path, kind):
    it = await page(client, f, path)
    r = await send(client, f.owner, path, it, f.eve)
    assert r.status_code == 200, r.text
    assert [p["name"] for p in r.json()["sent_to"]] == ["Eve"]
    (line,) = await _bell(client, f.eve)
    assert (line["kind"], line["names"], line["page_title"]) == (kind, ["Sam"], "Nora turns 6")
    assert line["page_path"] == it["link"]["path"]
    assert (line["diary_id"], line["diary_name"]) == (None, None)
    assert await _new(client, f.eve) == 1
    token = line["page_path"].removeprefix("/p/")
    assert (await client.get(f"/v1/public/{token}")).status_code == 200


@pytest.mark.parametrize(("path", "kind"), KINDS)
async def test_sent_again_or_by_the_other_parent_is_one_line(client, db_session, f, path, kind):
    uma = await make_user(db_session, display_name="Uma")
    await share(db_session, f.diary, uma, role="editor")
    await make_friends(db_session, uma.id, f.eve.id)
    await db_session.commit()
    it = await page(client, f, path)
    for who in (f.owner, f.owner, uma):
        assert (await send(client, who, path, it, f.eve)).status_code == 200
    (line,) = await _bell(client, f.eve)
    assert line["names"] == ["Sam"]
    assert await _new(client, f.eve) == 1


@pytest.mark.parametrize(("path", "kind"), KINDS)
async def test_a_page_that_is_closed_is_not_offered(client, db_session, f, path, kind):
    """The number on the bell agrees with its lines each time."""
    it = await page(client, f, path)
    await send(client, f.owner, path, it, f.eve)
    url = f"/v1/{path}/{it['id']}"

    async def seen() -> tuple[int, int]:
        return len(await _bell(client, f.eve)), await _new(client, f.eve)

    async def do(what: str) -> None:
        r = await client.post(f"{url}/{what}", headers=auth(f.owner))
        assert r.status_code == 200, r.text

    assert await seen() == (1, 1)
    await do("link/off")
    assert await seen() == (0, 0)
    await do("link/new")  # the new address, not the one that was turned off
    (line,) = await _bell(client, f.eve)
    assert line["page_path"] != it["link"]["path"]
    await do("unpublish")
    assert await seen() == (0, 0)
    await do("publish")
    assert await seen() == (1, 1)
    model, day = (WishList, "list_date") if kind == "wish_list" else (Party, "party_date")
    from datetime import date

    for ahead, lines in ((-7, 1), (-9, 0)):  # the page itself closes a week after its date
        when = date.fromisoformat(days_from_today(ahead))
        await db_session.execute(update(model).values({day: when}))
        await db_session.commit()
        assert await seen() == (lines, lines)


@pytest.mark.parametrize(("path", "kind"), KINDS)
async def test_a_friend_who_was_removed_loses_the_line(client, db_session, f, path, kind):
    it = await page(client, f, path)
    await send(client, f.owner, path, it, f.eve)
    r = await client.post(
        "/v1/friends/remove", json={"user_id": str(f.eve.id)}, headers=auth(f.owner)
    )
    assert r.status_code == 204
    assert (await _bell(client, f.eve), await _new(client, f.eve)) == ([], 0)


@pytest.mark.parametrize(("path", "kind"), KINDS)
async def test_who_may_send_what_to_whom(client, db_session, f, path, kind):
    draft = await page(client, f, path, publish=False)
    r = await send(client, f.owner, path, draft, f.eve)
    assert (r.status_code, code(r)) == (409, "page_closed")
    it = await page(client, f, path)
    r = await send(client, f.owner, path, it, f.ana)
    assert (r.status_code, code(r)) == (404, "not_a_friend")
    assert (await send(client, f.mary, path, it, f.eve)).status_code == 403  # a viewer
    assert (await send(client, f.eve, path, it, f.owner)).status_code == 404  # an outsider
    f.eve.display_name = " "
    await db_session.commit()
    r = await send(client, f.owner, path, it, f.eve)
    assert (r.status_code, code(r)) == (409, "friend_has_no_name")
    assert await db_session.scalar(select(func.count()).select_from(FriendSend)) == 0


@pytest.mark.parametrize(("path", "kind"), KINDS)
async def test_viewers_are_not_told_whom_it_was_sent_to(client, db_session, f, path, kind):
    it = await page(client, f, path)
    await send(client, f.owner, path, it, f.eve)
    url = f"/v1/{path}/{it['id']}"
    assert (await client.get(url, headers=auth(f.mary))).json()["sent_to"] is None
    assert len((await client.get(url, headers=auth(f.owner))).json()["sent_to"]) == 1


@pytest.mark.parametrize(("path", "kind"), KINDS)
async def test_a_deleted_page_takes_it_along(client, db_session, f, path, kind):
    it = await page(client, f, path)
    await send(client, f.owner, path, it, f.eve)
    r = await client.delete(f"/v1/{path}/{it['id']}", headers=auth(f.owner))
    assert r.status_code == 204
    assert await db_session.scalar(select(func.count()).select_from(FriendSend)) == 0


@pytest.mark.parametrize(("path", "kind"), KINDS)
async def test_who_was_taken_off_the_diary_tells_nobody_about_it(client, db_session, f, path, kind):
    uma = await make_user(db_session, display_name="Uma")
    await share(db_session, f.diary, uma, role="editor")
    await make_friends(db_session, uma.id, f.eve.id)
    await db_session.commit()
    it = await page(client, f, path)
    assert (await send(client, uma, path, it, f.eve)).status_code == 200
    assert len(await _bell(client, f.eve)) == 1
    url = f"/v1/diaries/{f.diary.id}/permissions/{uma.id}"
    r = await client.delete(url, headers=auth(f.owner))
    assert r.status_code == 204, r.text
    assert (await _bell(client, f.eve), await _new(client, f.eve)) == ([], 0)
    # Eve can be told again, by somebody who may.
    url = f"/v1/{path}/{it['id']}"
    assert (await client.get(url, headers=auth(f.owner))).json()["sent_to"] == []
    await send(client, f.owner, path, it, f.eve)
    (line,) = await _bell(client, f.eve)
    assert line["names"] == ["Sam"]


@pytest.mark.parametrize(("path", "kind"), KINDS)
async def test_once_the_line_is_gone_it_can_be_sent_again(client, db_session, f, path, kind):
    it = await page(client, f, path)
    await send(client, f.owner, path, it, f.eve)
    await db_session.execute(
        update(FriendSend).values(created_at=datetime.now(UTC) - timedelta(days=31))
    )
    await db_session.commit()
    assert await _bell(client, f.eve) == []
    url = f"/v1/{path}/{it['id']}"
    assert (await client.get(url, headers=auth(f.owner))).json()["sent_to"] == []
    r = await send(client, f.owner, path, it, f.eve)
    assert [p["name"] for p in r.json()["sent_to"]] == ["Eve"]
    assert len(await _bell(client, f.eve)) == 1


@pytest.mark.parametrize(("path", "kind"), KINDS)
async def test_the_friends_page_knows_what_stays_open_by_its_link(
    client, db_session, f, path, kind
):
    async def sent_pages(who) -> list[str]:
        (friend,) = (await client.get("/v1/friends", headers=auth(who))).json()["friends"]
        return friend["sent_pages"]

    it = await page(client, f, path)
    await send(client, f.owner, path, it, f.eve)
    assert (await sent_pages(f.owner), await sent_pages(f.eve)) == (["Nora turns 6"], [])
    await client.post(f"/v1/{path}/{it['id']}/link/off", headers=auth(f.owner))
    assert await sent_pages(f.owner) == []


@pytest.mark.parametrize("new_links", [False, True])
@pytest.mark.parametrize(("path", "kind"), KINDS)
async def test_removing_a_friend_can_give_what_they_were_sent_a_new_link(
    client, db_session, f, path, kind, new_links
):
    """Only when asked: everybody else with the old link needs the new one too."""
    leo = await make_user(db_session, display_name="Leo")
    await make_friends(db_session, f.owner.id, leo.id)
    await db_session.commit()
    it, other = await page(client, f, path), await page(client, f, path)
    for friend in (f.eve, leo):
        await send(client, f.owner, path, it, friend)
    await send(client, f.owner, path, other, leo)  # Eve never got this one: it stays as it is
    body = {"user_id": str(f.eve.id), "new_links": new_links}
    r = await client.post("/v1/friends/remove", json=body, headers=auth(f.owner))
    assert r.status_code == 204, r.text

    async def opens(path_: str) -> bool:
        return (await client.get(f"/v1/public/{path_.removeprefix('/p/')}")).status_code == 200

    old = it["link"]["path"]
    assert await opens(old) is not new_links
    now = (await client.get(f"/v1/{path}/{it['id']}", headers=auth(f.owner))).json()["link"]["path"]
    assert (now != old) is new_links
    assert await opens(now)
    assert await opens(other["link"]["path"])
    assert now in {line["page_path"] for line in await _bell(client, leo)}  # Leo needs nothing


async def test_new_links_that_can_not_be_made_are_said_not_skipped(client, db_session, f):
    """Eve removed Sam a moment before: nothing says any more what Sam had sent."""
    it = await page(client, f, "parties")
    await send(client, f.owner, "parties", it, f.eve)
    r = await client.post(
        "/v1/friends/remove", json={"user_id": str(f.owner.id)}, headers=auth(f.eve)
    )
    assert r.status_code == 204
    body = {"user_id": str(f.eve.id), "new_links": True}
    r = await client.post("/v1/friends/remove", json=body, headers=auth(f.owner))
    assert (r.status_code, code(r)) == (409, "sent_pages_changed")
