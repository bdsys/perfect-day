"""Migration 0066: the day each person last looked, filled in for people already in a diary,
so nobody who reads it starts at "not yet"."""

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


def test_fills_the_day_for_existing_people(scratch_db_url):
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
            expected = {
                # The diary's own day: 23:30 the evening before in Los Angeles.
                person(conn, "America/Los_Angeles", joined, seen): date(2026, 12, 20),
                person(conn, "UTC", joined, seen): date(2026, 12, 21),
                # An unknown zone name counts as UTC and doesn't stop the migration.
                person(conn, "Not/AZone", joined, seen): date(2026, 12, 21),
                # Joined before looks were kept, not seen since: the day they joined.
                person(conn, "UTC", joined, None): date(2026, 11, 25),
                # Joined after, and never opened it.
                person(conn, "UTC", "2026-12-20T12:00:00Z", None): None,
            }
        command.upgrade(cfg, "0066")
        with engine.connect() as conn:
            rows = conn.execute(sa.text("SELECT id, last_looked_on FROM diary_permissions"))
            assert {i: day for i, day in rows.all()} == expected
    finally:
        engine.dispose()
