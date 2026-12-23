"""Migration 0056: when and by whom a photo was added; existing rows stay empty."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0056_test"
NEW_COLUMNS = {"added_at", "added_by_user_id"}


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


def test_existing_photos_stay_empty_and_it_goes_back(scratch_db_url):
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    engine = sa.create_engine(scratch_db_url)

    def columns() -> set[str]:
        return {c["name"] for c in sa.inspect(engine).get_columns("entry_photos")}

    command.upgrade(cfg, "0049")
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                """
                WITH u AS (
                    INSERT INTO users (id, email) VALUES (gen_random_uuid(), 'a@example.com')
                    RETURNING id
                ), d AS (
                    INSERT INTO diaries (id, owner_user_id, name, slug, timezone)
                    SELECT gen_random_uuid(), id, 'D', 'd', 'UTC' FROM u RETURNING id
                ), e AS (
                    INSERT INTO entries (id, diary_id, entry_date, created_by)
                    SELECT gen_random_uuid(), id, '2026-05-16', 'manual' FROM d RETURNING id
                ), p AS (
                    INSERT INTO photos (id, user_id, s3_key, source)
                    SELECT gen_random_uuid(), id, 'k', 'upload' FROM u RETURNING id
                )
                INSERT INTO entry_photos (entry_id, photo_id) SELECT e.id, p.id FROM e, p
                """
            )
        )
    assert not NEW_COLUMNS & columns()

    command.upgrade(cfg, "0056")
    assert NEW_COLUMNS <= columns()
    with engine.begin() as conn:
        rows = conn.execute(sa.text("SELECT added_at, added_by_user_id FROM entry_photos")).all()
        assert rows == [(None, None)]
        # The previous release, which knows neither column, can still add photos.
        conn.execute(sa.text("UPDATE entry_photos SET added_by_user_id = (SELECT id FROM users)"))

    command.downgrade(cfg, "0049")
    assert not NEW_COLUMNS & columns()
    with engine.connect() as conn:
        assert conn.scalar(sa.text("SELECT count(*) FROM entry_photos")) == 1
    command.upgrade(cfg, "head")
    assert NEW_COLUMNS <= columns()
    engine.dispose()
