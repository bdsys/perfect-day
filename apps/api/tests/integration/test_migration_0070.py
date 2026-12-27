"""Migration 0070: special_day_choices, up and down; one row per person and holiday."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0070_test"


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


INSERT = (
    "INSERT INTO special_day_choices (id, user_id, day, is_on) "
    "SELECT gen_random_uuid(), id, 'x', {on} FROM users"
)


def test_up_down_up(scratch_db_url):
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    engine = sa.create_engine(scratch_db_url)

    command.upgrade(cfg, "0070")
    command.downgrade(cfg, "-1")  # whichever migration comes before it
    assert not sa.inspect(engine).has_table("special_day_choices")
    command.upgrade(cfg, "0070")
    with engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email) VALUES (gen_random_uuid(), 'a@example.com')")
        )
        conn.execute(sa.text(INSERT.format(on="true")))
    for broken in (INSERT.format(on="false"), INSERT.format(on="NULL").replace("'x'", "'y'")):
        with pytest.raises(sa.exc.IntegrityError), engine.begin() as conn:
            conn.execute(sa.text(broken))  # a second row for the day; a row that says nothing
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM users"))
        assert conn.scalar(sa.text("SELECT count(*) FROM special_day_choices")) == 0
    engine.dispose()
