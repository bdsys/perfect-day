"""Migration 0029: which past events the name rule may use."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from alembic.config import Config
from sqlalchemy.exc import IntegrityError

from alembic import command

SCRATCH_DB = "migration_0029_test"
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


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


def _add_diary(conn: sa.Connection, key: str, *, source: str, cursor=None, event=False):
    """A diary with one rule, as the previous release writes it: without the new columns."""
    user_id, diary_id, rule_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    conn.execute(
        sa.text("INSERT INTO users (id, email) VALUES (:id, :e)"),
        {"id": user_id, "e": f"{user_id}@example.com"},
    )
    conn.execute(
        sa.text(
            "INSERT INTO diaries (id, owner_user_id, name, slug, timezone, subject_relation, "
            "tone_hint) VALUES (:id, :u, 'D', :slug, 'UTC', 'child', 'warm')"
        ),
        {"id": diary_id, "u": user_id, "slug": key},
    )
    conn.execute(
        sa.text("INSERT INTO scan_jobs (id, diary_id, last_calendar_cursor) VALUES (:i, :d, :c)"),
        {"i": uuid.uuid4(), "d": diary_id, "c": cursor},
    )
    conn.execute(
        sa.text(
            "INSERT INTO auto_creation_rules (id, diary_id, name, enabled, condition, options, "
            "source) VALUES (:id, :d, 'R', true, '{}', '{}', :s)"
        ),
        {"id": rule_id, "d": diary_id, "s": source},
    )
    if event:
        conn.execute(
            sa.text(
                "INSERT INTO events (id, diary_id, source, payload) "
                "VALUES (:id, :d, 'google_calendar', '{}')"
            ),
            {"id": uuid.uuid4(), "d": diary_id},
        )
    return rule_id


def _choice(conn: sa.Connection, rule_id: uuid.UUID):
    return tuple(
        conn.execute(
            sa.text("SELECT past_until, past_picks FROM auto_creation_rules WHERE id = :id"),
            {"id": rule_id},
        ).one()
    )


def test_up_and_down(scratch_db_url):
    cfg = _alembic(scratch_db_url)
    command.upgrade(cfg, "0028")
    engine = sa.create_engine(scratch_db_url)
    try:
        with engine.begin() as conn:
            never = _add_diary(conn, "never", source="auto_name")
            cursor = _add_diary(conn, "cursor", source="auto_name", cursor="t")
            event = _add_diary(conn, "event", source="auto_name", event=True)
            user_rule = _add_diary(conn, "user", source="user", cursor="t", event=True)
        command.upgrade(cfg, "0029")
        with engine.begin() as conn:
            assert _choice(conn, never) == (None, None)
            assert _choice(conn, cursor) == (EPOCH, [])
            assert _choice(conn, event) == (EPOCH, [])
            assert _choice(conn, user_rule) == (None, None)
            after = _add_diary(conn, "after", source="auto_name")  # as after a rollback
            assert _choice(conn, after) == (None, None)
        for half in (
            "UPDATE auto_creation_rules SET past_until = now() WHERE id = :id",
            "UPDATE auto_creation_rules SET past_picks = '[]' WHERE id = :id",
        ):
            with pytest.raises(IntegrityError), engine.begin() as conn:
                conn.execute(sa.text(half), {"id": after})
        command.downgrade(cfg, "0028")
        columns = {c["name"] for c in sa.inspect(engine).get_columns("auto_creation_rules")}
        assert not columns & {"past_until", "past_picks"}
        command.upgrade(cfg, "0029")
    finally:
        engine.dispose()
