"""Phone notices, as the browser asks: possible, on, still on, off."""

from __future__ import annotations

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select

from app.core.config import get_settings
from app.models import PushSubscription
from app.services.web_push import _b64, _point
from tests.integration.sharing_helpers import (
    PASSWORD,
    accept,
    confirm_email,
    invite,
    make_shared_diary,
)

URL = "/v1/auth/me/push"
PHONE = "https://fcm.googleapis.com/fcm/send/phone"


def _sub(endpoint=PHONE) -> dict:
    key = ec.generate_private_key(ec.SECP256R1())
    keys = {"p256dh": _b64(_point(key.public_key())), "auth": _b64(b"a" * 16)}
    return {"endpoint": endpoint, "expirationTime": None, "keys": keys}


async def _sign_in(client, email: str, new: bool = False) -> dict[str, str]:
    """Headers as one browser sends them: the access token and its refresh cookie."""
    path = "/v1/auth/register" if new else "/v1/auth/login"
    body = {"email": email, "password": PASSWORD} | ({"ai_agreement": True} if new else {})
    r = await client.post(path, json=body)
    assert r.status_code in (200, 201), r.text
    if new:
        await confirm_email(email)
    return {
        "Authorization": f"Bearer {r.json()['access_token']}",
        "Cookie": f"refresh_token={r.cookies['refresh_token']}",
    }


@pytest.fixture
def key_set(monkeypatch):
    monkeypatch.setenv("VAPID_PRIVATE_KEY", "11" * 32)
    get_settings.cache_clear()


@pytest.fixture
async def shared(client, key_set):
    """(the owner's headers, the diary, a member's headers)."""
    owner, diary_id = await make_shared_diary(client, "owner@example.com")
    member = await _sign_in(client, "gran@example.com", new=True)
    token = (await invite(client, owner, diary_id, "gran@example.com"))["token"]
    assert (await accept(client, member, token)).status_code == 200
    return owner, diary_id, member


async def _rows(db) -> list[PushSubscription]:
    stmt = select(PushSubscription).order_by(PushSubscription.created_at)
    return list((await db.scalars(stmt.execution_options(populate_existing=True))).all())


async def _forget(db) -> None:
    from app.services.entry_notices import forget_ended

    await forget_ended(db)


async def test_offered_only_to_family_and_only_with_a_key(client, shared, monkeypatch):
    owner, _, member = shared
    r = (await client.get(URL, headers=member)).json()
    assert r["available"] is True
    assert len(r["public_key"]) == 87
    nobody = {"available": False, "public_key": None}
    assert (await client.get(URL, headers=owner)).json() == nobody
    assert (await client.get(URL)).status_code == 401
    monkeypatch.setenv("VAPID_PRIVATE_KEY", "")
    get_settings.cache_clear()
    assert (await client.get(URL, headers=member)).json() == nobody
    assert (await client.put(URL, headers=member, json=_sub())).status_code == 409


async def test_on_checked_and_off(client, shared, db_session):
    owner, _, member = shared
    where = {"endpoint": PHONE}
    assert (await client.post(f"{URL}/check", headers=member, json=where)).json() == {"on": False}
    assert (await client.put(URL, headers=member, json=_sub())).status_code == 204
    assert (await client.put(URL, headers=member, json=_sub())).status_code == 204
    assert len(await _rows(db_session)) == 1
    assert (await client.post(f"{URL}/check", headers=member, json=where)).json() == {"on": True}

    # Nobody else can ask about it, or turn it off.
    other = await _sign_in(client, "owner@example.com")
    assert (await client.post(f"{URL}/check", headers=other, json=where)).json() == {"on": False}
    assert (await client.post(f"{URL}/off", headers=other, json=where)).status_code == 204
    assert len(await _rows(db_session)) == 1

    assert (await client.post(f"{URL}/off", headers=member, json=where)).status_code == 204
    assert await _rows(db_session) == []


@pytest.mark.parametrize(
    ("change", "detail"),
    [
        ({"endpoint": "https://169.254.169.254/latest"}, "unsupported_push_service"),
        ({"endpoint": "http://fcm.googleapis.com/x"}, "unsupported_push_service"),
        ({"endpoint": "https://wns2.notify.windows.com/w"}, "unsupported_push_service"),
        ({"keys": {"p256dh": "AAAA", "auth": "AAAA"}}, "invalid_keys"),
    ],
)
async def test_refused(client, shared, db_session, change, detail):
    _, _, member = shared
    r = await client.put(URL, headers=member, json=_sub() | change)
    assert r.status_code == 422
    assert r.json()["error"]["message"] == detail
    assert await _rows(db_session) == []


async def test_needs_the_browsers_own_sign_in(client, shared, db_session):
    owner, _, member = shared
    client.cookies.clear()
    bare = {"Authorization": member["Authorization"]}
    assert (await client.put(URL, headers=bare, json=_sub())).status_code == 409
    theirs = await _sign_in(client, "owner@example.com")
    client.cookies.clear()
    mixed = bare | {"Cookie": theirs["Cookie"]}
    assert (await client.put(URL, headers=mixed, json=_sub())).status_code == 409
    assert await _rows(db_session) == []


async def test_signing_out_ends_that_phone_only(client, shared, db_session):
    _, _, member = shared
    tablet = await _sign_in(client, "gran@example.com")
    client.cookies.clear()
    await client.put(URL, headers=member, json=_sub())
    await client.put(URL, headers=tablet, json=_sub(PHONE + "-tablet"))
    assert (await client.post("/v1/auth/logout", headers=member)).status_code == 204
    await _forget(db_session)
    assert [r.endpoint for r in await _rows(db_session)] == [PHONE + "-tablet"]


@pytest.mark.parametrize("how", ["everywhere", "account"])
async def test_ending_every_session_ends_every_phone(client, shared, db_session, how):
    _, _, member = shared
    client.cookies.clear()
    await client.put(URL, headers=member, json=_sub())
    if how == "everywhere":
        r = await client.post("/v1/auth/logout-all", headers=member)
    else:
        r = await client.delete("/v1/auth/account", headers=member)
    assert r.status_code in (200, 204)
    if how == "everywhere":
        # Signing in again before the worker has cleaned up doesn't bring it back.
        again = await _sign_in(client, "gran@example.com")
        r = await client.post(f"{URL}/check", headers=again, json={"endpoint": PHONE})
        assert r.json() == {"on": False}
    await _forget(db_session)
    assert await _rows(db_session) == []


async def test_a_refresh_keeps_it_and_a_new_sign_in_takes_it_over(client, shared, db_session):
    _, _, member = shared
    client.cookies.clear()
    await client.put(URL, headers=member, json=_sub())
    first = (await _rows(db_session))[0].session_family_id
    r = await client.post("/v1/auth/refresh", headers={"Cookie": member["Cookie"]})
    assert r.status_code == 200, r.text
    client.cookies.clear()
    await _forget(db_session)
    assert len(await _rows(db_session)) == 1

    again = await _sign_in(client, "gran@example.com")
    client.cookies.clear()
    r = await client.post(f"{URL}/check", headers=again, json={"endpoint": PHONE})
    assert r.json() == {"on": True}
    assert (await _rows(db_session))[0].session_family_id != first


async def test_a_browser_has_one_owner_and_a_person_ten_phones(client, shared, db_session):
    owner, diary_id, member = shared
    client.cookies.clear()
    for n in range(11):
        r = await client.put(URL, headers=member, json=_sub(f"{PHONE}-{n}"))
        assert r.status_code == 204, r.text
    kept = [r.endpoint for r in await _rows(db_session)]
    assert kept == [f"{PHONE}-{n}" for n in range(1, 11)]

    aunt = await _sign_in(client, "aunt@example.com", new=True)
    client.cookies.clear()
    token = (await invite(client, owner, diary_id, "aunt@example.com"))["token"]
    assert (await accept(client, aunt, token)).status_code == 200
    await client.put(URL, headers=aunt, json=_sub(f"{PHONE}-5"))
    r = await client.post(f"{URL}/check", headers=member, json={"endpoint": f"{PHONE}-5"})
    assert r.json() == {"on": False}
    assert len(await _rows(db_session)) == 10
