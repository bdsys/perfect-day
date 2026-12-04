"""Real database errors through SQLAlchemy and asyncpg: the saved value never comes out (row 78).

A temporary table keeps these independent of the app's schema; the errors are the same kinds.
"""

from __future__ import annotations

import pytest
import sqlalchemy.exc
from sqlalchemy import text

from app.core.redact import safe_error_text, safe_traceback

T = "Zebra Recital Xq7"


@pytest.fixture
async def scratch(db_session):
    await db_session.execute(
        text(
            "CREATE TEMP TABLE scratch_items ("
            " title text NOT NULL UNIQUE,"
            " kind text CONSTRAINT ck_scratch_kind CHECK (kind <> 'bad'),"
            " n integer)"
        )
    )
    await db_session.execute(text("INSERT INTO scratch_items (title) VALUES ('taken')"))
    yield db_session
    await db_session.rollback()


async def _error(session, sql: str, **params) -> sqlalchemy.exc.DBAPIError:
    await session.execute(text("SAVEPOINT s"))
    with pytest.raises(sqlalchemy.exc.DBAPIError) as info:
        await session.execute(text(sql), params)
    await session.execute(text("ROLLBACK TO SAVEPOINT s"))
    return info.value


def _assert_safe(err: BaseException, *present: str) -> None:
    assert T in str(err), "the test must put the title in the raw error"
    for out in (safe_error_text(err), safe_traceback(err)):
        assert T not in out, out
        for p in present:
            assert p in out, out


async def test_not_null_keeps_first_line(scratch):
    err = await _error(scratch, "INSERT INTO scratch_items (title, kind) VALUES (NULL, :t)", t=T)
    _assert_safe(err, "NotNullViolationError", 'null value in column "title"')


async def test_check_failure_names_the_constraint(scratch):
    err = await _error(scratch, "INSERT INTO scratch_items (title, kind) VALUES (:t, 'bad')", t=T)
    _assert_safe(err, "CheckViolationError", "ck_scratch_kind")


async def test_unique(scratch):
    await scratch.execute(text("INSERT INTO scratch_items (title) VALUES (:t)"), {"t": T})
    err = await _error(scratch, "INSERT INTO scratch_items (title) VALUES (:t)", t=T)
    _assert_safe(err, "UniqueViolationError", "duplicate key value")


async def test_data_error_drops_message(scratch):
    # Cast on the server (asyncpg would check a uuid parameter itself, see the next test).
    err = await _error(scratch, "SELECT CAST(CAST(:t AS text) AS uuid)", t=T)
    _assert_safe(err, "22P02")


async def test_asyncpg_argument_error_drops_message(scratch):
    err = await _error(scratch, "INSERT INTO scratch_items (title, n) VALUES ('x', :t)", t=T)
    _assert_safe(err, "DataError")
