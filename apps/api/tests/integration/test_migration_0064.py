"""Migration 0064: diaries.birth_date, empty for every existing diary; it goes back cleanly."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0064_test"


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


def test_up_down_up_leaves_existing_diaries_without_one(scratch_db_url):
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    engine = sa.create_engine(scratch_db_url)

    def has_column() -> bool:
        return "birth_date" in {c["name"] for c in sa.inspect(engine).get_columns("diaries")}

    command.upgrade(cfg, "0064")
    command.downgrade(cfg, "-1")  # whichever migration comes before it
    assert not has_column()
    with engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email) VALUES (gen_random_uuid(), 'old@example.com')")
        )
        conn.execute(
            sa.text(
                "INSERT INTO diaries (id, owner_user_id, name, slug, timezone, subject_relation) "
                "SELECT gen_random_uuid(), id, 'D', 'd', 'UTC', 'child' FROM users"
            )
        )
    command.upgrade(cfg, "0064")
    assert has_column()
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT birth_date FROM diaries")).scalar_one() is None
    engine.dispose()
