# ruff: noqa: S608 - the ids are the constants below
"""Migration 0077: a friend for each owner and member there is, once, and back again."""

from __future__ import annotations

import sqlalchemy as sa
from alembic.config import Config

from alembic import command
from tests.integration.test_migration_0069 import scratch_db_url  # noqa: F401 - a fixture


def _id(n: str) -> str:
    return f"00000000-0000-0000-0000-0000000000{n}"


ANA, BEN, CLEO = _id("0a"), _id("0b"), _id("0c")
D1, D2, D3 = _id("d1"), _id("d2"), _id("d3")


def test_owner_and_member_pairs_become_friends_once(scratch_db_url):  # noqa: F811
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    engine = sa.create_engine(scratch_db_url)
    command.upgrade(cfg, "0076")
    with engine.begin() as conn:
        for statement in (
            "INSERT INTO users (id, email) VALUES "
            f"('{ANA}', 'a@example.com'), ('{BEN}', 'b@example.com'), ('{CLEO}', 'c@example.com')",
            "INSERT INTO diaries (id, owner_user_id, name, slug, timezone) VALUES "
            f"('{D1}', '{ANA}', 'One', 'one', 'UTC'), ('{D2}', '{ANA}', 'Two', 'two', 'UTC'), "
            f"('{D3}', '{BEN}', 'Three', 'three', 'UTC')",
            # Ben is in both of Ana's diaries and she is in his: one friendship. Cleo and Ben
            # are in one diary together, which makes neither the other's friend.
            "INSERT INTO diary_permissions (id, diary_id, user_id, role) VALUES "
            f"('{_id('f1')}', '{D1}', '{BEN}', 'viewer'), "
            f"('{_id('f2')}', '{D2}', '{BEN}', 'editor'), "
            f"('{_id('f3')}', '{D3}', '{ANA}', 'viewer'), "
            f"('{_id('f4')}', '{D1}', '{CLEO}', 'viewer')",
        ):
            conn.execute(sa.text(statement))
    command.upgrade(cfg, "0077")
    with engine.connect() as conn:
        found = conn.execute(sa.text("SELECT user_a_id, user_b_id FROM friendships")).all()
    assert sorted((str(a), str(b)) for a, b in found) == [(ANA, BEN), (ANA, CLEO)]
    command.downgrade(cfg, "0076")
    assert "friendships" not in sa.inspect(engine).get_table_names()
    command.upgrade(cfg, "0077")
    engine.dispose()
