"""Migration 0051 (row 49): the restore link's email kind and token purpose, there and back."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic.config import Config
from sqlalchemy.exc import IntegrityError

from alembic import command

SCRATCH_DB = "migration_0051_test"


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


def test_new_kinds_allowed_then_removed_on_the_way_back(scratch_db_url):
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", scratch_db_url)
    engine = sa.create_engine(scratch_db_url)

    def mail(kind: str) -> None:
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO email_outbox (id, user_id, to_address, kind, subject) "
                    "SELECT gen_random_uuid(), id, email, :k, 's' FROM users"
                ),
                {"k": kind},
            )

    def token(purpose: str) -> None:
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO email_tokens (id, user_id, purpose, token_hash, expires_at) "
                    "SELECT gen_random_uuid(), id, :p, gen_random_uuid()::text, now() FROM users"
                ),
                {"p": purpose},
            )

    def kept() -> tuple[list[str], list[str]]:
        with engine.connect() as conn:
            kinds = conn.scalars(sa.text("SELECT kind FROM email_outbox ORDER BY kind")).all()
            purposes = conn.scalars(
                sa.text("SELECT purpose FROM email_tokens ORDER BY purpose")
            ).all()
        return list(kinds), list(purposes)

    command.upgrade(cfg, "0057")
    with engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email) VALUES (gen_random_uuid(), 'a@example.com')")
        )
    mail("password_reset")
    token("reset")
    for refused in (lambda: mail("account_restore"), lambda: token("restore")):
        with pytest.raises(IntegrityError):
            refused()

    command.upgrade(cfg, "0051")
    mail("account_restore")
    token("restore")
    with pytest.raises(IntegrityError):
        mail("something_else")
    assert kept() == (["account_restore", "password_reset"], ["reset", "restore"])

    command.downgrade(cfg, "0057")
    assert kept() == (["password_reset"], ["reset"])
    with pytest.raises(IntegrityError):
        token("restore")

    command.upgrade(cfg, "0051")
    mail("account_restore")
    engine.dispose()
