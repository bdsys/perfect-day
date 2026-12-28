# ruff: noqa: S608 - the ids are the constants below
"""Migration 0073: the list of small things begins with what is off today, and goes back."""

from __future__ import annotations

import sqlalchemy as sa
from alembic.config import Config

from alembic import command
from tests.integration.test_migration_0069 import scratch_db_url  # noqa: F401 - a fixture

A, B, D, E, P, Q = (f"00000000-0000-0000-0000-0000000000{n}" for n in "0a 0b d1 d2 a1 a2".split())
MAIN, FAMILY, ON = (f"00000000-0000-0000-0000-0000000000{n}" for n in "c1 c2 c3".split())
BEFORE = [
    f"INSERT INTO users (id, email, notify_roundup) VALUES ('{A}', 'a@example.com', false), "
    f"('{B}', 'b@example.com', true)",
    "INSERT INTO diaries (id, owner_user_id, name, slug, timezone, scan_enabled) VALUES "
    f"('{D}', '{A}', 'D', 'd', 'UTC', false), ('{E}', '{A}', 'E', 'e', 'UTC', true)",
    "INSERT INTO diary_calendar_filters (id, diary_id, google_calendar_id, enabled) VALUES "
    f"('{MAIN}', '{D}', 'primary', false), ('{FAMILY}', '{D}', 'family', false), "
    f"('{ON}', '{E}', 'primary', true)",
    "INSERT INTO parties (id, diary_id, title, party_date, start_time, cancelled_at) VALUES "
    f"('{P}', '{D}', 'P', '2026-12-27', '14:00', now()), "
    f"('{Q}', '{D}', 'Q', '2026-12-27', '14:00', NULL)",
]


def test_starts_with_what_is_off_records_from_then_on_and_goes_back(scratch_db_url):  # noqa: F811
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    engine = sa.create_engine(scratch_db_url)

    def rows() -> set[tuple[str, str, str]]:
        with engine.connect() as conn:
            found = conn.execute(sa.text("SELECT * FROM taken_back_records"))
            return {(r.subject, str(r.subject_id), r.state) for r in found}

    def run(*statements: str) -> None:
        with engine.begin() as conn:
            for statement in statements:
                conn.execute(sa.text(statement))

    command.upgrade(cfg, "0072")
    run(*BEFORE)
    off = {
        ("roundup", A, "gone"),
        ("scanning", D, "gone"),
        ("main_calendar", D, "gone"),
        ("calendar", FAMILY, "gone"),
        ("party_on", P, "gone"),
    }

    command.upgrade(cfg, "0073")
    assert rows() == off
    run(f"DELETE FROM parties WHERE id = '{Q}'", "UPDATE users SET notify_roundup = true")
    assert rows() == off | {("party", Q, "gone"), ("roundup", A, "back")}

    command.downgrade(cfg, "0072")
    assert "taken_back_records" not in sa.inspect(engine).get_table_names()
    with engine.connect() as conn:
        left = conn.execute(
            sa.text("SELECT proname FROM pg_proc WHERE proname LIKE '%taken_back%'")
        )
        assert left.all() == []
        keys = conn.scalars(sa.text("SELECT key FROM admin_status")).all()
        assert "taken_back" not in keys and "deletions_recording_since" in keys
    run("DELETE FROM parties", "UPDATE users SET password_hash = 'x'")  # no trigger is left

    command.upgrade(cfg, "head")
    assert ("calendar", FAMILY, "gone") in rows()
    engine.dispose()
