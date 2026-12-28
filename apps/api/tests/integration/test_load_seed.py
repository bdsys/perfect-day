"""The load test's made-up accounts (tracker row 135 item 6, scripts/load/run.py): each can
sign in, open its diary and see its photos. Seeds a few rows; sends no load."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]


def _run_module():
    spec = importlib.util.spec_from_file_location("load_run", ROOT / "scripts" / "load" / "run.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["load_run"] = module
    spec.loader.exec_module(module)
    return module


run = _run_module()


async def test_seeded_account_signs_in_and_opens_its_photo(db_session, client) -> None:
    [acct] = await run.seed_accounts(db_session, users=1, entries=1, photos=1, size=100)
    login = {"email": acct["email"], "password": run.LOAD_PASSWORD}
    r = await client.post("/v1/auth/login", json=login)
    assert r.status_code == 200, r.text
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    entries = await client.get(f"/v1/diaries/{acct['diary_id']}/entries", headers=h)
    assert entries.status_code == 200
    assert [e["id"] for e in entries.json()] == acct["entry_ids"]
    photo = await client.get(f"/v1/photos/{acct['photo_ids'][0]}?kind=thumb", headers=h)
    assert photo.status_code == 200
    assert len(photo.content) == 100


async def test_seeded_accounts_are_made_up(db_session, client) -> None:
    accts = await run.seed_accounts(db_session, users=3, entries=2, photos=2, size=10)
    assert [a["email"] for a in accts] == [
        "load-1@example.com",
        "load-2@example.com",
        "load-3@example.com",
    ]
    assert [len(a["entry_ids"]) for a in accts] == [2, 2, 2]
    assert [len(a["photo_ids"]) for a in accts] == [4, 4, 4]
    assert len({a["diary_id"] for a in accts}) == 3
