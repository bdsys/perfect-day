"""Migration 0058: every calendar is read in full once more."""

from __future__ import annotations

import uuid

import sqlalchemy as sa

from alembic import command
from tests.integration.test_migration_0050 import (  # noqa: F401 (scratch_db_url is a fixture)
    FAMILY,
    _add_diary,
    _alembic,
    scratch_db_url,
)


def test_clears_every_token(scratch_db_url):  # noqa: F811
    cfg = _alembic(scratch_db_url)
    command.upgrade(cfg, "0050")
    engine = sa.create_engine(scratch_db_url)
    try:
        with engine.begin() as conn:
            diary_id, _ = _add_diary(conn)
            ids = {"id": uuid.uuid4(), "d": diary_id}
            conn.execute(
                sa.text(
                    "INSERT INTO scan_jobs (id, diary_id, last_calendar_cursor) "
                    "VALUES (:id, :d, 'main')"
                ),
                ids,
            )
            conn.execute(
                sa.text(
                    "INSERT INTO diary_calendar_filters "
                    "(id, diary_id, google_calendar_id, sync_token) VALUES (:id, :d, :c, 'other')"
                ),
                {**ids, "c": FAMILY},
            )
        command.upgrade(cfg, "0058")
        with engine.begin() as conn:
            assert conn.scalar(sa.text("SELECT last_calendar_cursor FROM scan_jobs")) is None
            row = conn.execute(
                sa.text("SELECT sync_token, enabled FROM diary_calendar_filters")
            ).one()
            assert tuple(row) == (None, True)
        command.downgrade(cfg, "0050")
        command.upgrade(cfg, "0058")
    finally:
        engine.dispose()
