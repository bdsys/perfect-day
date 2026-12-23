"""Indexes behind the queries the app runs often (migration 0057).

Postgres doesn't index a foreign key's own column. Each case is the shape of a query in
the app; with sequential scans discouraged, the plan must use the named index. (On these
almost empty tables Postgres would otherwise rightly prefer to read the whole table.)
"""

from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from alembic.config import Config
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from alembic import command
from app.models import Base, DiaryPermission, Event, Photo, RefreshToken, ScanRun

ID = uuid.uuid4()

QUERIES = {
    # GET /v1/diaries/{id}/scan/runs (routers/v1/scan.py)
    "ix_scan_runs_diary_started": select(ScanRun)
    .where(ScanRun.diary_id == ID)
    .order_by(ScanRun.started_at.desc())
    .limit(50),
    # An entry's events: selectinload(Entry.events), every entry page (routers/v1/entries.py)
    "ix_events_entry_id": select(Event).where(Event.entry_id == ID),
    # GET /v1/photos, the photo library (routers/v1/photos.py)
    "ix_photos_user_created": select(Photo)
    .where(Photo.user_id == ID, Photo.deleted_at.is_(None), Photo.finalized_at.is_not(None))
    .order_by(Photo.created_at.desc()),
    # Diaries shared with a person: GET /v1/diaries, the feed (routers/v1/diaries.py)
    "ix_diary_permissions_user_id": select(DiaryPermission).where(DiaryPermission.user_id == ID),
    # POST /v1/auth/logout-all and account deletion (routers/v1/auth.py)
    "ix_refresh_tokens_user_id": select(RefreshToken).where(
        RefreshToken.user_id == ID, RefreshToken.revoked_at.is_(None)
    ),
}


@pytest.mark.parametrize("index", QUERIES)
def test_the_query_uses_its_index(sync_engine, index):
    sql = QUERIES[index].compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
    )
    with sync_engine.connect() as conn:
        conn.execute(sa.text("SET LOCAL enable_seqscan = off"))
        conn.execute(sa.text("SET LOCAL enable_bitmapscan = off"))
        plan = "\n".join(conn.exec_driver_sql(f"EXPLAIN {sql}".replace("%", "%%")).scalars())
    assert index in plan, plan
    assert "Sort" not in plan, plan  # the ordered ones come out of the index in order


SCRATCH_DB = "migration_0057_test"


def test_migration_0057_goes_up_and_back_and_matches_the_models(db_url_sync):
    admin = sa.create_engine(db_url_sync, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(sa.text(f"DROP DATABASE IF EXISTS {SCRATCH_DB}"))
        conn.execute(sa.text(f"CREATE DATABASE {SCRATCH_DB}"))
    url = db_url_sync.rsplit("/", 1)[0] + f"/{SCRATCH_DB}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    engine = sa.create_engine(url)
    in_models = {
        ix.name: [c.name for c in ix.columns]
        for table in Base.metadata.tables.values()
        for ix in table.indexes
        if ix.name in QUERIES
    }
    assert set(in_models) == set(QUERIES)

    def present() -> dict[str, list[str]]:
        inspector = sa.inspect(engine)
        return {
            ix["name"]: ix["column_names"]
            for table in ("scan_runs", "events", "photos", "diary_permissions", "refresh_tokens")
            for ix in inspector.get_indexes(table)
            if ix["name"] in QUERIES
        }

    try:
        command.upgrade(cfg, "0057")
        assert present() == in_models
        command.downgrade(cfg, "-1")
        assert present() == {}
        command.upgrade(cfg, "0057")
        assert present() == in_models
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(sa.text(f"DROP DATABASE IF EXISTS {SCRATCH_DB} WITH (FORCE)"))
        admin.dispose()
