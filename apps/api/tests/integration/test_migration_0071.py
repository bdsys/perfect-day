"""Migration 0071 (row 133): adds an empty column and an empty table, leaves the accounts
as they are, and comes off again. A scratch database, as in test_migration_0041.py."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.script import ScriptDirectory

from alembic import command

SCRATCH_DB = "migration_0071_test"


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


def test_up_and_down_with_an_account_in_place(scratch_db_url):
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    revision = ScriptDirectory.from_config(cfg).get_revision("0071")
    assert revision is not None
    before = revision.down_revision
    assert isinstance(before, str)
    command.upgrade(cfg, before)
    engine = sa.create_engine(scratch_db_url)
    try:
        with engine.begin() as c:
            c.execute(
                sa.text(
                    "INSERT INTO users (id, email, ai_agreed_at, ai_agreement_version)"
                    " VALUES (gen_random_uuid(), 'early@example.com', now(), '2026-12-16')"
                )
            )
        command.upgrade(cfg, "0071")
        with engine.begin() as c:
            row = c.execute(sa.text("SELECT agreed_change, ai_agreement_version FROM users")).one()
            assert tuple(row) == (None, "2026-12-16")
            c.execute(
                sa.text(
                    "INSERT INTO agreement_acceptances"
                    " (id, user_id, change_version, terms_version, accepted_at)"
                    " SELECT gen_random_uuid(), id, 1, '2026-12-27', now() FROM users"
                )
            )
            c.execute(sa.text("DELETE FROM users"))
            left = c.execute(sa.text("SELECT count(*) FROM agreement_acceptances")).scalar_one()
            assert left == 0  # goes with the account
        command.downgrade(cfg, before)
        inspector = sa.inspect(engine)
        assert not inspector.has_table("agreement_acceptances")
        assert "agreed_change" not in {c["name"] for c in inspector.get_columns("users")}
    finally:
        engine.dispose()
