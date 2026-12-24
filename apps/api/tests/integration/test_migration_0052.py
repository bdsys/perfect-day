"""Migration 0052 (row 128): one switch on users and an index, nothing else, and it goes
back cleanly."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0052_test"
INDEX = "ix_llm_generations_entry_id"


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

    def shape() -> tuple[bool, bool]:
        insp = sa.inspect(engine)
        return (
            "notify_diary" in {c["name"] for c in insp.get_columns("users")},
            INDEX in {i["name"] for i in insp.get_indexes("llm_generations")},
        )

    try:
        command.upgrade(cfg, "0052")
        command.downgrade(cfg, "0052-1")
        assert shape() == (False, False)
        with engine.begin() as conn:
            conn.execute(
                sa.text("INSERT INTO users (id, email) VALUES (gen_random_uuid(), 'a@example.com')")
            )
        command.upgrade(cfg, "0052")
        assert shape() == (True, True)
        with engine.begin() as conn:
            assert conn.scalar(sa.text("SELECT notify_diary FROM users")) is True
            # The release before this one doesn't know the column: its inserts still work.
            conn.execute(
                sa.text("INSERT INTO users (id, email) VALUES (gen_random_uuid(), 'b@example.com')")
            )
        command.downgrade(cfg, "0052-1")
        assert shape() == (False, False)
        command.upgrade(cfg, "0052")
        assert shape() == (True, True)
    finally:
        engine.dispose()


def test_the_model_has_the_index():
    from app.models import LLMGeneration

    assert INDEX in {ix.name for ix in LLMGeneration.__table__.indexes}
