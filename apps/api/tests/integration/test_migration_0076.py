# ruff: noqa: S608 - the ids are the constants below
"""Migration 0076: the list begins with what is hidden today and who may only look, goes on
from there, and goes back."""

from __future__ import annotations

import sqlalchemy as sa
from alembic.config import Config

from alembic import command
from tests.integration.test_migration_0069 import scratch_db_url  # noqa: F401 - a fixture


def _id(n: str) -> str:
    return f"00000000-0000-0000-0000-0000000000{n}"


ANA, BEN, CLEO, DIARY = (_id(n) for n in "0a 0b 0c d1".split())
SHOWN, PRIVATE, UNPUBLISHED, OLD_DRAFT, DRAFT = (_id(f"e{n}") for n in range(5))
LOOKS, EDITS = _id("b1"), _id("b2")
AS_EDITOR, AS_VIEWER = _id("c1"), _id("c2")


def _entry(i: str, status: str, by: str = "NULL", made: str = "2027-01-01") -> str:
    return f"('{i}', '{DIARY}', '2026-12-27', '{status}', 'manual', {by}, '{made}')"


BEFORE = [
    "INSERT INTO users (id, email) VALUES "
    f"('{ANA}', 'a@example.com'), ('{BEN}', 'b@example.com'), ('{CLEO}', 'c@example.com')",
    "INSERT INTO diaries (id, owner_user_id, name, slug, timezone) VALUES "
    f"('{DIARY}', '{ANA}', 'D', 'd', 'UTC')",
    "INSERT INTO entries "
    "(id, diary_id, entry_date, status, created_by, published_by_user_id, created_at) VALUES "
    + ", ".join(
        [
            _entry(SHOWN, "published", f"'{ANA}'"),
            _entry(PRIVATE, "just_us", f"'{ANA}'"),
            _entry(UNPUBLISHED, "draft", f"'{ANA}'"),
            # From before it was recorded who published an entry: it may have been.
            _entry(OLD_DRAFT, "draft", made="2026-12-01"),
            _entry(DRAFT, "draft"),
        ]
    ),
    "INSERT INTO diary_permissions (id, diary_id, user_id, role) VALUES "
    f"('{LOOKS}', '{DIARY}', '{BEN}', 'viewer'), ('{EDITS}', '{DIARY}', '{CLEO}', 'editor')",
    "INSERT INTO invitations (id, diary_id, invited_email, role, token, expires_at, "
    "accepted_at, accepted_by_user_id) VALUES "
    f"('{AS_EDITOR}', '{DIARY}', 'b@example.com', 'editor', 't1', now(), now(), '{BEN}'), "
    f"('{AS_VIEWER}', '{DIARY}', 'b@example.com', 'viewer', 't2', now(), now(), '{BEN}')",
]

# Something the list of 0073 already has.
COMMENT_GONE = (
    "INSERT INTO taken_back_records (subject, subject_id, state) "
    f"VALUES ('comment', '{_id('ff')}', 'gone')"
)


def test_starts_with_what_is_hidden_records_from_then_on_and_goes_back(
    scratch_db_url,  # noqa: F811
):
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    engine = sa.create_engine(scratch_db_url)

    def rows() -> list[tuple[str, str, str]]:
        with engine.connect() as conn:
            found = conn.execute(sa.text("SELECT * FROM taken_back_records ORDER BY seq"))
            return [(r.subject, str(r.subject_id), r.state) for r in found]

    def run(*statements: str) -> None:
        with engine.begin() as conn:
            for statement in statements:
                conn.execute(sa.text(statement))

    command.upgrade(cfg, "0075")
    run(*BEFORE)
    comment = ("comment", _id("ff"), "gone")
    run(COMMENT_GONE)
    start = {
        comment,
        ("entry_hidden", PRIVATE, "just_us"),
        ("entry_hidden", UNPUBLISHED, "draft"),
        ("entry_hidden", OLD_DRAFT, "draft"),
        ("member_viewer", LOOKS, "viewer"),
        ("member_viewer", AS_EDITOR, "viewer"),
    }

    command.upgrade(cfg, "0076")
    assert set(rows()) == start and len(rows()) == len(start)
    run(
        f"UPDATE entries SET status = 'published' WHERE id = '{DRAFT}'",  # everyday use
        f"UPDATE entries SET status = 'published' WHERE id = '{PRIVATE}'",
        f"UPDATE entries SET status = 'draft' WHERE id = '{SHOWN}'",
        f"UPDATE diary_permissions SET role = 'viewer' WHERE id = '{EDITS}'",
    )
    assert rows()[len(start) :] == [
        ("entry_hidden", PRIVATE, "back"),
        ("entry_hidden", SHOWN, "draft"),
        ("member_viewer", EDITS, "viewer"),
    ]
    # After a restore without the list, everything counts until the list is put over it.
    run(
        "INSERT INTO admin_status (key, value, updated_at) VALUES "
        "('last_restore', '{\"ignore_before\": \"2027-01-01T00:00:00+00:00\"}', now())",
        f"UPDATE entries SET status = 'draft' WHERE id = '{DRAFT}'",
        "DELETE FROM taken_back_records",
        f"UPDATE entries SET status = 'published' WHERE id = '{DRAFT}'",
    )
    assert rows() == [("entry_hidden", DRAFT, "back")]

    run(COMMENT_GONE)
    command.downgrade(cfg, "0075")
    assert rows() == [comment]  # the list of 0073 stays
    run("UPDATE entries SET status = 'draft'", "UPDATE diary_permissions SET role = 'viewer'")
    assert rows() == [comment]
    with engine.connect() as conn:
        left = conn.execute(
            sa.text("SELECT proname FROM pg_proc WHERE proname LIKE '%taken_back%'")
        )
        assert not {
            "record_taken_back_state",
            "taken_back_entry_status",
            "taken_back_member_role",
        } & {r.proname for r in left}

    command.upgrade(cfg, "head")
    assert ("member_viewer", EDITS, "viewer") in rows()
    engine.dispose()
