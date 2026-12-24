"""Migration 0067 (just for us): the new status, and going back without showing one."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.exc import IntegrityError

from alembic import command

SCRATCH_DB = "migration_0067_test"
INDEX = "ix_entries_feed"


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
    before = ScriptDirectory.from_config(cfg).get_revision("0067").down_revision
    engine = sa.create_engine(scratch_db_url)

    def add(status: str) -> None:
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO entries (id, diary_id, entry_date, status, created_by, "
                    "published_at) SELECT gen_random_uuid(), id, '2026-12-01', :status, "
                    "'manual', now() FROM diaries"
                ),
                {"status": status},
            )

    def index_covers() -> str:
        with engine.connect() as conn:
            return conn.scalar(
                sa.text("SELECT indexdef FROM pg_indexes WHERE indexname = :name"), {"name": INDEX}
            )

    try:
        command.upgrade(cfg, before)
        with engine.begin() as conn:
            conn.execute(
                sa.text("INSERT INTO users (id, email) VALUES (gen_random_uuid(), 'a@example.com')")
            )
            conn.execute(
                sa.text(
                    "INSERT INTO diaries (id, owner_user_id, name, slug, timezone) "
                    "SELECT gen_random_uuid(), id, 'Diary', 'diary', 'UTC' FROM users"
                )
            )
        add("published")
        with pytest.raises(IntegrityError):
            add("just_us")
        assert "just_us" not in index_covers()

        command.upgrade(cfg, "0067")
        add("just_us")
        with pytest.raises(IntegrityError):
            add("everyone")
        assert "just_us" in index_covers()

        command.downgrade(cfg, before)
        with engine.connect() as conn:
            rows = conn.execute(sa.text("SELECT status, published_at IS NULL FROM entries"))
            # Hidden still: a draft, not something the family can suddenly read.
            assert sorted(tuple(r) for r in rows) == [("draft", True), ("published", False)]
        assert "just_us" not in index_covers()
        command.upgrade(cfg, "0067")
    finally:
        engine.dispose()
