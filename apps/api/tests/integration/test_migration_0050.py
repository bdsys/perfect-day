"""Migration 0050: events kept per calendar, and the chosen calendars' columns."""

from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from alembic.config import Config
from sqlalchemy.exc import IntegrityError

from alembic import command

SCRATCH_DB = "migration_0050_test"
FAMILY = "family@group.calendar.google.com"
NEW_COLUMNS = {"name", "sync_token", "last_read_at", "choose_past", "past_until", "problem"}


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


def _alembic(url: str) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def _add_diary(conn: sa.Connection) -> tuple[uuid.UUID, uuid.UUID]:
    """A diary and an entry in it."""
    user_id, diary_id, entry_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    conn.execute(
        sa.text("INSERT INTO users (id, email) VALUES (:id, 'a@example.com')"), {"id": user_id}
    )
    conn.execute(
        sa.text(
            "INSERT INTO diaries (id, owner_user_id, name, slug, timezone, subject_relation, "
            "tone_hint) VALUES (:id, :u, 'D', 'd', 'UTC', 'child', 'warm')"
        ),
        {"id": diary_id, "u": user_id},
    )
    conn.execute(
        sa.text(
            "INSERT INTO entries (id, diary_id, entry_date, status, created_by) "
            "VALUES (:id, :d, '2026-12-01', 'draft', 'auto')"
        ),
        {"id": entry_id, "d": diary_id},
    )
    return diary_id, entry_id


def _add_event(conn: sa.Connection, diary_id, external_id, *, entry_id=None, calendar_id=None):
    """Without calendar_id: as the release before 0050 writes it, also after a rollback."""
    column, value = (", calendar_id", ", :c") if calendar_id else ("", "")
    event_id = uuid.uuid4()
    conn.execute(
        sa.text(
            f"INSERT INTO events (id, diary_id, entry_id, source, external_id, payload{column}) "  # noqa: S608
            f"VALUES (:id, :d, :e, 'google_calendar', :x, '{{}}'{value})"
        ),
        {"id": event_id, "d": diary_id, "e": entry_id, "x": external_id, "c": calendar_id},
    )
    return event_id


def test_up_and_down(scratch_db_url):
    cfg = _alembic(scratch_db_url)
    command.upgrade(cfg, "0052")
    engine = sa.create_engine(scratch_db_url)
    try:
        with engine.begin() as conn:
            diary_id, entry_id = _add_diary(conn)
            before = _add_event(conn, diary_id, "swim")
        command.upgrade(cfg, "0050")

        with engine.begin() as conn:
            assert conn.scalar(sa.text("SELECT calendar_id FROM events")) == "primary"
            # The family calendar's copies, one of them already on an entry.
            on_entry = _add_event(
                conn, diary_id, "swim", entry_id=entry_id, calendar_id=FAMILY
            )
            main = _add_event(conn, diary_id, "dentist")
            _add_event(conn, diary_id, "dentist", calendar_id=FAMILY)
            only = _add_event(conn, diary_id, "party", calendar_id=FAMILY)
            conn.execute(
                sa.text(
                    "INSERT INTO diary_calendar_filters (id, diary_id, google_calendar_id) "
                    "VALUES (:id, :d, :c)"
                ),
                {"id": uuid.uuid4(), "d": diary_id, "c": FAMILY},
            )
            assert conn.scalar(sa.text("SELECT choose_past FROM diary_calendar_filters")) is False
        with pytest.raises(IntegrityError), engine.begin() as conn:
            _add_event(conn, diary_id, "swim")  # the same calendar's twice
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(sa.text("UPDATE diary_calendar_filters SET problem = 'odd'"))

        command.downgrade(cfg, "0052")
        with engine.begin() as conn:
            kept = set(conn.execute(sa.text("SELECT id FROM events")).scalars())
        assert kept == {on_entry, main, only}
        assert before not in kept
        inspector = sa.inspect(engine)
        assert "calendar_id" not in {c["name"] for c in inspector.get_columns("events")}
        filters = {c["name"] for c in inspector.get_columns("diary_calendar_filters")}
        assert not filters & NEW_COLUMNS
        assert "ix_events_diary_source_external_id" in {
            i["name"] for i in inspector.get_indexes("events")
        }
        command.upgrade(cfg, "0050")
    finally:
        engine.dispose()
