"""Force the order of two transactions, without sleeps.

`paused_before_commit` stops one request when all its work is done but not yet saved.
`blocked_or_done` then waits until the other side is really waiting for a database lock,
or has finished because nothing held it back.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.database import get_db, get_session_factory

GIVE_UP_AFTER = 30  # seconds; only a broken test gets here


async def blocked_or_done(engine: AsyncEngine, task: asyncio.Task) -> bool:
    """True once some session waits for a lock, False if *task* finished instead."""
    async with asyncio.timeout(GIVE_UP_AFTER):
        async with engine.connect() as conn:
            conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
            while not task.done():
                waiting = await conn.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted"))
                if waiting:
                    return True
    return False


class Pause:
    def __init__(self) -> None:
        self.reached = asyncio.Event()
        self.go = asyncio.Event()

    async def wait_reached(self) -> None:
        async with asyncio.timeout(GIVE_UP_AFTER):
            await self.reached.wait()


@asynccontextmanager
async def paused_before_commit(client, path: str) -> AsyncIterator[Pause]:
    """Hold the first request to *path* just before its commit, until `go` is set.

    Later requests, to the same path or another, run normally.
    """
    pause = Pause()
    app = client._transport.app

    async def pausing_get_db(request: Request) -> AsyncGenerator[AsyncSession, None]:
        async with get_session_factory()() as session:
            try:
                yield session
                await session.flush()
                if request.url.path == path and not pause.reached.is_set():
                    pause.reached.set()
                    async with asyncio.timeout(GIVE_UP_AFTER):
                        await pause.go.wait()
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = pausing_get_db
    try:
        yield pause
    finally:
        pause.go.set()
        app.dependency_overrides.pop(get_db, None)
