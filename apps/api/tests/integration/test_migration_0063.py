"""Migration 0063: the date erasing starts from, and the table of erased calendar events."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0063_test"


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


def test_records_when_it_ran_touches_no_row_and_goes_back(scratch_db_url):
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    engine = sa.create_engine(scratch_db_url)

    def since() -> datetime | None:
        with engine.connect() as conn:
            value = conn.scalar(
                sa.text("SELECT value FROM admin_status WHERE key = 'trash_erasing_since'")
            )
        return datetime.fromisoformat(value["since"]) if value else None

    def deleted_at() -> datetime:
        with engine.connect() as conn:
            return conn.scalar(sa.text("SELECT deleted_at FROM photos"))

    command.upgrade(cfg, "0049")
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "WITH u AS (INSERT INTO users (id, email) "
                "VALUES (gen_random_uuid(), 'a@example.com') RETURNING id) "
                "INSERT INTO photos (id, user_id, s3_key, source, deleted_at) "
                "SELECT gen_random_uuid(), id, 'k', 'upload', '2026-01-01+00' FROM u"
            )
        )
    before = deleted_at()

    command.upgrade(cfg, "0063")
    recorded = since()
    assert recorded is not None and recorded.tzinfo is not None
    assert abs(datetime.now(tz=UTC) - recorded) < timedelta(minutes=5)
    assert deleted_at() == before
    assert "erased_happenings" in sa.inspect(engine).get_table_names()

    command.downgrade(cfg, "0049")
    assert since() is None
    assert "erased_happenings" not in sa.inspect(engine).get_table_names()
    assert deleted_at() == before

    command.upgrade(cfg, "head")
    assert since() is not None
    engine.dispose()
