"""Migration 0048: users.session_version, 0 for every existing account; it goes back cleanly."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0048_test"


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


def test_up_down_up_keeps_existing_accounts_at_zero(scratch_db_url):
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    engine = sa.create_engine(scratch_db_url)

    def has_column() -> bool:
        return "session_version" in {c["name"] for c in sa.inspect(engine).get_columns("users")}

    command.upgrade(cfg, "0047")
    with engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email) VALUES (gen_random_uuid(), 'old@example.com')")
        )
    assert not has_column()
    command.upgrade(cfg, "0048")
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT session_version FROM users")).scalar_one() == 0
    command.downgrade(cfg, "0047")
    assert not has_column()
    command.upgrade(cfg, "head")
    assert has_column()
    engine.dispose()
