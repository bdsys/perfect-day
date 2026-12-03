"""Migration 0028: users.theme."""

from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from alembic.config import Config
from sqlalchemy.exc import IntegrityError

from alembic import command

SCRATCH_DB = "migration_0028_test"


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


def _add_user(conn: sa.Connection) -> uuid.UUID:
    """As the previous release inserts one: without naming the column."""
    user_id = uuid.uuid4()
    conn.execute(
        sa.text("INSERT INTO users (id, email) VALUES (:id, :email)"),
        {"id": user_id, "email": f"{user_id}@example.com"},
    )
    return user_id


def _set_theme(conn: sa.Connection, user_id: uuid.UUID, theme: str | None) -> None:
    conn.execute(
        sa.text("UPDATE users SET theme = :t WHERE id = :id"), {"t": theme, "id": user_id}
    )


def test_up_and_down(scratch_db_url):
    cfg = _alembic(scratch_db_url)
    command.upgrade(cfg, "0027")
    engine = sa.create_engine(scratch_db_url)
    try:
        with engine.begin() as conn:
            before = _add_user(conn)
        command.upgrade(cfg, "0028")
        with engine.begin() as conn:
            after = _add_user(conn)
            themes = dict(conn.execute(sa.text("SELECT id, theme FROM users")).all())
            assert themes == {before: "system", after: "system"}
            for theme in ("system", "light", "dark"):
                _set_theme(conn, after, theme)
        for bad in ("blue", None):
            with pytest.raises(IntegrityError), engine.begin() as conn:
                _set_theme(conn, after, bad)
        command.downgrade(cfg, "0027")
        assert "theme" not in {c["name"] for c in sa.inspect(engine).get_columns("users")}
        command.upgrade(cfg, "0028")
    finally:
        engine.dispose()
