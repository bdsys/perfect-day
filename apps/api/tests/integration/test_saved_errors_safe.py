"""A scan's saved error holds safe text only (tracker row 78).

`scan_runs.errors[].detail` is never sent to the browser, but it stays in the database.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import asyncpg.exceptions as pg
import sqlalchemy.exc
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.integration.test_calendar_connection import _diary_with_google
from tests.integration.test_scan_retry import _make_due, _scan_again

T = "Zebra Recital Xq7"


def db_error() -> sqlalchemy.exc.IntegrityError:
    orig = pg.CheckViolationError.new(
        {
            "M": 'new row for relation "events" violates check constraint "ck_events_kind"',
            "D": f"Failing row contains ({T}, x)",
            "C": "23514",
            "S": "ERROR",
        }
    )
    return sqlalchemy.exc.IntegrityError("INSERT INTO events (title) VALUES ($1)", (T,), orig)


async def test_scan_detail_is_safe(client: AsyncClient, db_session: AsyncSession):
    diary = await _diary_with_google(db_session)
    await _make_due(diary)
    run = await _scan_again(diary, sync=AsyncMock(side_effect=db_error()))
    (error,) = run.errors
    assert T not in error["detail"]
    assert "IntegrityError" in error["detail"] and "ck_events_kind" in error["detail"]
