"""Migration 0066: the day each person last looked. Nothing is counted from before it, and
people already in a diary are marked so, so nobody who reads it starts at "not yet"."""

from __future__ import annotations

import uuid
from datetime import date

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

SCRATCH_DB = "migration_0066_test"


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


def test_people_already_in_a_diary_start_uncounted(scratch_db_url):
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    engine = sa.create_engine(scratch_db_url)

    def person(conn, zone: str, joined: str, seen: str | None) -> uuid.UUID:
        """A member of a new diary in *zone*; returns the permission's id."""
        ids = {k: uuid.uuid4() for k in ("owner", "member", "diary", "perm")}
        for who in ("owner", "member"):
            conn.execute(
                sa.text("INSERT INTO users (id, email) VALUES (:id, :email)"),
                {"id": ids[who], "email": f"{ids[who]}@example.com"},
            )
        conn.execute(
            sa.text(
                "INSERT INTO diaries (id, owner_user_id, name, slug, timezone, "
                "subject_relation, tone_hint) VALUES (:diary, :owner, 'D', 'd', :zone, 'self', '')"
            ),
            {"diary": ids["diary"], "owner": ids["owner"], "zone": zone},
        )
        conn.execute(
            sa.text(
                "INSERT INTO diary_permissions "
                "(id, diary_id, user_id, role, created_at, entries_seen_at) VALUES "
                "(:perm, :diary, :member, 'viewer', "
                "CAST(:joined AS timestamptz), CAST(:seen AS timestamptz))"
            ),
            {
                "perm": ids["perm"],
                "diary": ids["diary"],
                "member": ids["member"],
                "joined": joined,
                "seen": seen,
            },
        )
        return ids["perm"]

    try:
        command.upgrade(cfg, "0066")
        command.downgrade(cfg, "0066-1")
        assert "last_looked_on" not in {
            c["name"] for c in sa.inspect(engine).get_columns("diary_permissions")
        }
        joined, seen = "2026-11-25T12:00:00Z", "2026-12-21T07:30:00Z"
        with engine.begin() as conn:
            seen_before = person(conn, "America/Los_Angeles", joined, seen)
            never_seen = person(conn, "UTC", joined, None)
        command.upgrade(cfg, "0066")
        with engine.begin() as conn:
            joined_after = person(conn, "UTC", "2026-12-27T12:00:00Z", None)
            rows = conn.execute(sa.text("SELECT id, last_looked_on FROM diary_permissions"))
            assert {i: day for i, day in rows.all()} == {
                seen_before: date.min,
                never_seen: date.min,
                joined_after: None,
            }
    finally:
        engine.dispose()
