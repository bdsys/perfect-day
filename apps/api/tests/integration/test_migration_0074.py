"""Migration 0074: entries.title_kept_from_ai, empty for every existing entry, and back."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0074_test"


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

    def has_column() -> bool:
        columns = sa.inspect(engine).get_columns("entries")
        return "title_kept_from_ai" in {c["name"] for c in columns}

    command.upgrade(cfg, "0074")
    command.downgrade(cfg, "-1")  # whichever migration comes before it
    assert not has_column()
    with engine.begin() as conn:
        for statement in (
            "INSERT INTO users (id, email) VALUES (gen_random_uuid(), 'old@example.com')",
            "INSERT INTO diaries (id, owner_user_id, name, slug, timezone) "
            "SELECT gen_random_uuid(), id, 'D', 'd', 'UTC' FROM users",
            "INSERT INTO entries (id, diary_id, entry_date, title, created_by) "
            "SELECT gen_random_uuid(), id, '2026-05-19', 'Birthday', 'manual' FROM diaries",
        ):
            conn.execute(sa.text(statement))
    command.upgrade(cfg, "0074")
    assert has_column()
    with engine.connect() as conn:
        row = conn.execute(sa.text("SELECT title, title_kept_from_ai FROM entries")).one()
        assert tuple(row) == ("Birthday", None)
    engine.dispose()
