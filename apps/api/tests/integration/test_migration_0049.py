"""Migration 0049: email_daily_sends, seeded per UTC day from the outbox's sent rows."""

from __future__ import annotations

import datetime as dt

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0049_test"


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


def test_seeded_per_utc_day_from_sent_rows_and_goes_back(scratch_db_url):
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    engine = sa.create_engine(scratch_db_url)

    def has_table() -> bool:
        return "email_daily_sends" in sa.inspect(engine).get_table_names()

    command.upgrade(cfg, "0048")
    with engine.begin() as conn:
        uid = conn.execute(
            sa.text(
                "INSERT INTO users (id, email) VALUES (gen_random_uuid(), 'a@example.com') "
                "RETURNING id"
            )
        ).scalar_one()
        rows = [
            ("sent", "2026-12-20 23:59:00+00"),  # the 20th in UTC
            ("sent", "2026-12-21 00:00:00+00"),
            ("sent", "2026-12-20 17:30:00-08"),  # 01:30 UTC on the 21st
            ("failed", None),
            ("pending", None),
            ("skipped", None),
        ]
        for status, sent_at in rows:
            conn.execute(
                sa.text(
                    "INSERT INTO email_outbox (id, user_id, to_address, kind, subject, status, "
                    "sent_at) VALUES (gen_random_uuid(), :u, 'a@example.com', 'confirm_email', "
                    "'s', :st, CAST(:at AS timestamptz))"
                ),
                {"u": uid, "st": status, "at": sent_at},
            )
    assert not has_table()

    command.upgrade(cfg, "0049")
    with engine.connect() as conn:
        counts = dict(conn.execute(sa.text("SELECT day, sent FROM email_daily_sends")).all())
    assert counts == {dt.date(2026, 12, 20): 1, dt.date(2026, 12, 21): 2}

    command.downgrade(cfg, "0048")
    assert not has_table()
    command.upgrade(cfg, "head")
    assert has_table()
    engine.dispose()
