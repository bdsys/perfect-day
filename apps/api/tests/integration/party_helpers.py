"""Shared setup for the invitation (party) integration tests."""

from __future__ import annotations

from tests.integration.wish_list_helpers import (  # noqa: F401  (re-exported for the tests)
    _add_item,
    _member,
    _new_list,
    _owner,
    _set_display_name,
)


async def _new_party(client, headers, did, title="Emma's 6th birthday", **extra) -> dict:
    body = {"title": title, "party_date": "2026-12-14", "start_time": "14:00:00", **extra}
    r = await client.post(f"/v1/diaries/{did}/parties", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


async def _publish(client, headers, pid) -> dict:
    r = await client.post(f"/v1/parties/{pid}/publish", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


async def _token_of(client, headers, pid) -> str:
    r = await client.get(f"/v1/parties/{pid}", headers=headers)
    assert r.json()["link"] is not None, r.text
    return r.json()["link"]["token"]
