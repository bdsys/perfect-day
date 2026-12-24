"""The real-visitor check's test account gets made-up data, once (tracker row 135).

`scripts/grafana/real_visitor_account.py` seeds it through the public API, the same way the
check then reads it.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.services import admin_ops

SCRIPT = Path(__file__).resolve().parents[4] / "scripts" / "grafana" / "real_visitor_account.py"
EMAIL = "real-visitor-check@example.com"
PASSWORD = "made-up-password-123"  # noqa: S105 - a test account's made-up password


def _script():
    spec = importlib.util.spec_from_file_location("real_visitor_account", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["real_visitor_account"] = module
    spec.loader.exec_module(module)
    return module


def _make_account(sync_engine) -> None:
    with Session(sync_engine) as db:
        admin_ops.create_user(db, email=EMAIL, password=PASSWORD, tier="free")
        db.commit()


def _one(sync_engine, sql: str):
    with sync_engine.connect() as conn:
        return conn.execute(sa.text(sql), {"e": EMAIL}).one()


def _counts(sync_engine) -> tuple[int, int, int]:
    return tuple(
        _one(
            sync_engine,
            """SELECT
                 (SELECT count(*) FROM diaries d JOIN users u ON u.id = d.owner_user_id
                   WHERE u.email = :e),
                 (SELECT count(*) FROM entries e JOIN diaries d ON d.id = e.diary_id
                   JOIN users u ON u.id = d.owner_user_id WHERE u.email = :e),
                 (SELECT count(*) FROM photos p JOIN users u ON u.id = p.user_id
                   WHERE u.email = :e)""",
        )
    )


async def test_seed_makes_a_diary_entry_and_photo_once(client, sync_engine) -> None:
    script = _script()
    _make_account(sync_engine)

    first = await script.seed(client, EMAIL, PASSWORD)

    assert first.created is True
    agreed, comments, reactions, roundup = _one(
        sync_engine,
        "SELECT ai_agreed_at, notify_comments, notify_reactions, notify_roundup"
        " FROM users WHERE email = :e",
    )
    assert agreed is not None
    assert (comments, reactions, roundup) == (False, False, False)
    name, title, status = _one(
        sync_engine,
        """SELECT d.name, e.title, e.status FROM entries e JOIN diaries d ON d.id = e.diary_id
           JOIN users u ON u.id = d.owner_user_id WHERE u.email = :e""",
    )
    assert (name, title, status) == ("Synthetic check", "Synthetic check entry", "published")
    assert _counts(sync_engine) == (1, 1, 1)

    second = await script.seed(client, EMAIL, PASSWORD)

    assert second.created is False
    assert (second.diary_id, second.entry_id, second.photo_id) == (
        first.diary_id,
        first.entry_id,
        first.photo_id,
    )
    assert _counts(sync_engine) == (1, 1, 1)


async def test_seed_never_connects_google(client, sync_engine) -> None:
    script = _script()
    _make_account(sync_engine)

    await script.seed(client, EMAIL, PASSWORD)

    (tokens,) = _one(
        sync_engine,
        "SELECT count(*) FROM oauth_tokens t JOIN users u ON u.id = t.user_id WHERE u.email = :e",
    )
    assert tokens == 0
