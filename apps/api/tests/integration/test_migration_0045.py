"""Migration 0045 (row 122): only new tables and columns, so existing rows and the
previous release are untouched, and it goes back cleanly."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0045_test"


@pytest.fixture
def scratch_db_url(db_url_sync):
    admin = sa.create_engine(db_url_sync, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(sa.text(f"DROP DATABASE IF EXISTS {SCRATCH_DB}"))
        conn.execute(sa.text(f"CREATE DATABASE {SCRATCH_DB}"))
    yield db_url_sync.rsplit("/", 1)[0] + f"/{SCRATCH_DB}"
    with admin.connect() as conn:
        conn.execute(sa.text(f"DROP DATABASE IF EXISTS {SCRATCH_DB} WITH (FORCE)"))
    admin.dispose()


def test_up_down_up(scratch_db_url):
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    engine = sa.create_engine(scratch_db_url)

    def shape() -> tuple[bool, ...]:
        insp = sa.inspect(engine)
        tables = set(insp.get_table_names())
        users = {c["name"] for c in insp.get_columns("users")}
        diaries = {c["name"] for c in insp.get_columns("diaries")}
        return (
            {"entry_reactions", "entry_comments"} <= tables,
            {"notify_comments", "notify_reactions", "bell_seen_at"} <= users,
            "talk_seen_at" in diaries,
        )

    try:
        command.upgrade(cfg, "0044")
        with engine.begin() as conn:
            conn.execute(
                sa.text("INSERT INTO users (id, email) VALUES (gen_random_uuid(), 'a@example.com')")
            )
        command.upgrade(cfg, "0045")
        assert shape() == (True, True, True)
        with engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT notify_comments, notify_reactions, bell_seen_at FROM users")
            ).one()
        assert tuple(row) == (True, True, None)
        command.downgrade(cfg, "0044")
        assert shape() == (False, False, False)
        command.upgrade(cfg, "0045")
        assert shape() == (True, True, True)
    finally:
        engine.dispose()
